"""API-Tests für /api/notifications (Welle 5, Agent 11)."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.notifications import router as notifications_router
from kobra.db import Database
from kobra.notifications import NotificationService


class ApiController:
    def __init__(self) -> None:
        self.demo = False

    async def demo_mode_enabled(self) -> bool:
        return self.demo


class RecordingSender:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str]] = []
        self.fail = False

    async def __call__(self, config: dict[str, Any], text: str) -> None:
        self.calls.append((dict(config), text))
        if self.fail:
            raise RuntimeError("Versand kaputt")


def build_app(
    settings,
    controller: ApiController,
    telegram: RecordingSender,
    email: RecordingSender,
    *,
    with_service: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not with_service:
            yield
            return
        db = Database(settings.db_path)
        await db.connect()
        svc = NotificationService(
            db,
            settings,
            controller=controller,
            telegram_sender=telegram,
            email_sender=email,
        )
        app.state.notifications = svc
        app.state.controller = controller
        try:
            yield
        finally:
            await svc.stop()
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.state.controller = controller
    app.include_router(notifications_router)
    return app


@pytest.fixture
def api(settings):
    controller = ApiController()
    telegram = RecordingSender()
    email = RecordingSender()
    app = build_app(settings, controller, telegram, email)
    with TestClient(app) as client:
        client.app.state.test_controller = controller
        client.app.state.test_telegram = telegram
        client.app.state.test_email = email
        yield client


def seed_notifications(settings, entries: list[dict[str, Any]]) -> None:
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            for entry in entries:
                await db.execute(
                    "INSERT INTO notifications(created_at, kind, severity, title, message, "
                    "data_json, read, dedupe_key, delivery_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        entry["created_at"],
                        entry.get("kind", "print_finished"),
                        entry.get("severity", "info"),
                        entry.get("title", "Titel"),
                        entry.get("message", "Text"),
                        json.dumps(entry.get("data", {}), ensure_ascii=False),
                        1 if entry.get("read") else 0,
                        entry.get("dedupe_key"),
                        json.dumps(entry["delivery"], ensure_ascii=False)
                        if entry.get("delivery") is not None
                        else None,
                    ),
                )
        finally:
            await db.close()

    asyncio.run(body())


def test_empty_list(api):
    res = api.get("/api/notifications")
    assert res.status_code == 200
    assert res.json() == {
        "notifications": [],
        "unread": 0,
        "total": 0,
        "limit": 50,
        "offset": 0,
        "demo": False,
    }


def test_list_filter_paging_order_and_demo_flag(api, settings):
    seed_notifications(
        settings,
        [
            {
                "created_at": "2026-12-29T10:00:00+00:00",
                "title": "Alt",
                "read": True,
            },
            {
                "created_at": "2026-12-29T11:00:00+00:00",
                "title": "Mittel",
                "kind": "print_started",
                "data": {"filename": "a.gcode"},
                "delivery": {"telegram": "sent", "email": "disabled"},
            },
            {
                "created_at": "2026-12-29T12:00:00+00:00",
                "title": "Neu",
                "severity": "warn",
                "kind": "print_paused",
            },
        ],
    )
    res = api.get("/api/notifications")
    assert res.status_code == 200
    body = res.json()
    assert body["unread"] == 2
    assert body["total"] == 3
    assert [n["title"] for n in body["notifications"]] == ["Neu", "Mittel", "Alt"]
    assert body["notifications"][0]["read"] is False
    assert body["notifications"][1]["data"] == {"filename": "a.gcode"}
    assert body["notifications"][1]["delivery"] == {
        "telegram": "sent",
        "email": "disabled",
    }
    assert body["notifications"][2]["read"] is True
    assert body["notifications"][2]["delivery"] is None

    res = api.get("/api/notifications", params={"unread_only": 1})
    assert res.status_code == 200
    assert res.json()["total"] == 2
    assert [n["title"] for n in res.json()["notifications"]] == ["Neu", "Mittel"]

    res = api.get("/api/notifications", params={"unread_only": 0, "limit": 1, "offset": 1})
    body = res.json()
    assert body["total"] == 3
    assert len(body["notifications"]) == 1
    assert body["notifications"][0]["title"] == "Mittel"
    assert body["limit"] == 1 and body["offset"] == 1

    api.app.state.test_controller.demo = True
    assert api.get("/api/notifications").json()["demo"] is True

    assert api.get("/api/notifications", params={"limit": 0}).status_code == 422
    assert api.get("/api/notifications", params={"limit": 201}).status_code == 422
    assert api.get("/api/notifications", params={"offset": -1}).status_code == 422


def test_mark_read_read_all_delete(api, settings):
    seed_notifications(
        settings,
        [
            {"created_at": "2026-12-29T10:00:00+00:00", "title": "Eins"},
            {"created_at": "2026-12-29T11:00:00+00:00", "title": "Zwei"},
        ],
    )
    items = api.get("/api/notifications").json()["notifications"]
    first_id = next(n["id"] for n in items if n["title"] == "Eins")
    second_id = next(n["id"] for n in items if n["title"] == "Zwei")

    res = api.post(f"/api/notifications/{first_id}/read")
    assert res.status_code == 200
    body = res.json()
    assert body["notification"]["read"] is True
    assert body["unread"] == 1

    res = api.post("/api/notifications/99999/read")
    assert res.status_code == 404
    assert res.json()["detail"] == "Meldung nicht gefunden."

    res = api.post("/api/notifications/read-all")
    assert res.status_code == 200
    assert res.json() == {
        "ok": True,
        "message": "Alle Meldungen als gelesen markiert.",
        "unread": 0,
    }
    assert api.get("/api/notifications").json()["unread"] == 0

    res = api.delete(f"/api/notifications/{second_id}")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Meldung gelöscht.", "unread": 0}
    assert api.get("/api/notifications").json()["total"] == 1

    res = api.delete("/api/notifications/99999")
    assert res.status_code == 404
    assert res.json()["detail"] == "Meldung nicht gefunden."

    res = api.delete("/api/notifications")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Meldungen gelöscht.", "unread": 0}
    assert api.get("/api/notifications").json()["total"] == 0


def test_settings_and_test_message_endpoints(api):
    res = api.get("/api/notifications/settings")
    assert res.status_code == 200
    body = res.json()
    assert body["telegram"] == {
        "enabled": False,
        "chat_id": "",
        "token_configured": False,
    }
    assert body["smtp"]["port"] == 587
    assert body["smtp"]["security"] == "starttls"
    assert body["smtp"]["password_configured"] is False
    assert "nur bei geöffneter Seite" in body["browser_note"]
    assert body["untested_note"]

    res = api.put("/api/notifications/settings", json={"telegram_chat_id": "ungültig!"})
    assert res.status_code == 400
    assert res.json() == {"detail": "Chat-ID ist ungültig."}

    res = api.put(
        "/api/notifications/settings",
        json={"telegram_enabled": True, "telegram_chat_id": "12345"},
    )
    assert res.status_code == 400
    assert res.json() == {
        "detail": "Telegram ist nicht vollständig eingerichtet (Bot-Token und Chat-ID nötig)."
    }

    token = "123456:APITOKENGEHEIM1234567890"
    res = api.put(
        "/api/notifications/settings",
        json={"telegram_token": token, "telegram_chat_id": "12345"},
    )
    assert res.status_code == 200
    assert res.json()["telegram"]["token_configured"] is True
    assert token not in res.text
    assert token not in api.get("/api/notifications/settings").text

    res = api.put("/api/notifications/settings", json={"telegram_enabled": True})
    assert res.status_code == 200
    assert res.json()["telegram"]["enabled"] is True
    assert token not in res.text

    res = api.post("/api/notifications/test", json={"channel": "telegram"})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Testnachricht gesendet."}
    calls = api.app.state.test_telegram.calls
    assert len(calls) == 1
    assert calls[0][0] == {"token": token, "chat_id": "12345"}
    assert calls[0][1] == "Kobra S1 Control Center: Testnachricht."

    api.app.state.test_telegram.fail = True
    res = api.post("/api/notifications/test", json={"channel": "telegram"})
    assert res.status_code == 502
    assert res.json() == {"detail": "Testnachricht konnte nicht gesendet werden."}
    assert token not in res.text

    res = api.post("/api/notifications/test", json={"channel": "sms"})
    assert res.status_code == 400
    assert res.json() == {"detail": "Unbekannter Kanal."}

    res = api.post("/api/notifications/test", json={"channel": "email"})
    assert res.status_code == 400
    assert res.json() == {"detail": "E-Mail ist nicht vollständig eingerichtet."}

    res = api.put(
        "/api/notifications/settings",
        json={
            "smtp_enabled": True,
            "smtp_host": "smtp.example.test",
            "smtp_from": "a@example.test",
            "smtp_to": "b@example.test",
        },
    )
    assert res.status_code == 200
    assert res.json()["smtp"]["enabled"] is True
    res = api.post("/api/notifications/test", json={"channel": "email"})
    assert res.status_code == 200
    assert len(api.app.state.test_email.calls) == 1

    res = api.put("/api/notifications/settings", json={"smtp_enabled": "ja"})
    assert res.status_code == 400
    assert res.json() == {"detail": "smtp_enabled muss true oder false sein."}

    res = api.put("/api/notifications/settings", json={"telegram_enabled": False})
    assert res.status_code == 200
    assert res.json()["telegram"]["enabled"] is False

    assert api.post("/api/notifications/test", json={}).status_code == 400
    assert api.put("/api/notifications/settings", json={}).status_code == 200


def test_service_missing_returns_503(settings):
    controller = ApiController()
    app = build_app(
        settings,
        controller,
        RecordingSender(),
        RecordingSender(),
        with_service=False,
    )
    with TestClient(app) as client:
        for method, path in (
            ("get", "/api/notifications"),
            ("post", "/api/notifications/read-all"),
            ("get", "/api/notifications/settings"),
            ("put", "/api/notifications/settings"),
            ("post", "/api/notifications/test"),
            ("post", "/api/notifications/1/read"),
            ("delete", "/api/notifications/1"),
            ("delete", "/api/notifications"),
        ):
            kwargs = {"json": {}} if method in ("put", "post") else {}
            res = getattr(client, method)(path, **kwargs)
            assert res.status_code == 503, (method, path)
            assert res.json() == {
                "detail": "Der Benachrichtigungsdienst ist nicht eingerichtet."
            }
