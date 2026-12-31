"""Tests für den Benachrichtigungsdienst (Welle 5, Agent 11)."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

import pytest

from kobra.db import Database
from kobra.notifications import (
    ACE_ERROR_CODES,
    NotificationError,
    NotificationService,
)
from kobra.schemas import Connection, Job, PrinterError, PrinterState


class FakeBus:
    def __init__(self, fail: bool = False) -> None:
        self.events: list[dict[str, Any]] = []
        self.fail = fail

    async def broadcast(self, event: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("Bus kaputt")
        self.events.append(event)


class FakeController:
    def __init__(self, state: PrinterState | None = None) -> None:
        self.state = state or make_state()
        self.bus = FakeBus()
        self.token_store: Any = None
        self.demo = False

    async def get_state(self) -> PrinterState:
        return self.state

    async def demo_mode_enabled(self) -> bool:
        return self.demo


class FakeTokenStore:
    def __init__(self, state: str = "valid", expires_at: str | None = None) -> None:
        self.payload = {"state": state, "expires_at": expires_at}

    def status(self) -> dict[str, Any]:
        return dict(self.payload)


class FakeMaintenance:
    def __init__(self, tasks: list[dict[str, Any]] | None = None) -> None:
        self.tasks = list(tasks or [])
        self.fail = False

    async def due_tasks(self) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("Wartung kaputt")
        return list(self.tasks)


class RecordingSender:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str]] = []
        self.fail = False

    async def __call__(self, config: dict[str, Any], text: str) -> None:
        self.calls.append((dict(config), text))
        if self.fail:
            secret = config.get("token") or config.get("password") or ""
            raise RuntimeError(f"Versand fehlgeschlagen {secret}")


def make_state(
    source: str = "live",
    status: str = "idle",
    online: bool | None = True,
    filename: str | None = None,
    error: PrinterError | None = None,
    cloud: str = "connected",
) -> PrinterState:
    return PrinterState(
        source=source,  # type: ignore[arg-type]
        online=online,
        status=status,  # type: ignore[arg-type]
        job=Job(filename=filename) if filename else None,
        error=error,
        connection=Connection(
            cloud=cloud,  # type: ignore[arg-type]
            mqtt="connected" if cloud == "connected" else "off",
            last_update="2026-12-29T10:00:00+00:00",
        ),
    )


@asynccontextmanager
async def service_ctx(
    settings,
    *,
    controller: FakeController | None = None,
    maintenance: FakeMaintenance | None = None,
    telegram_sender: Any = None,
    email_sender: Any = None,
):
    db = Database(settings.db_path)
    await db.connect()
    svc = NotificationService(
        db,
        settings,
        controller=controller,
        maintenance=maintenance,
        telegram_sender=telegram_sender or RecordingSender(),
        email_sender=email_sender or RecordingSender(),
    )
    try:
        yield db, svc
    finally:
        await svc.stop()
        await db.close()


async def _kinds(svc: NotificationService) -> list[str]:
    listing = await svc.list(limit=200)
    return [item["kind"] for item in listing["notifications"]]


# ------------------------------------------------------------------ Übergänge
def test_baseline_emits_nothing(settings):
    async def body():
        controller = FakeController(
            make_state(
                status="printing",
                filename="boot.gcode",
                error=PrinterError(code=11801, message="Spaghetti erkannt"),
            )
        )
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            await svc.poll_once()
            assert await _kinds(svc) == []
            assert await svc.unread_count() == 0

    asyncio.run(body())


def test_print_transitions_and_broadcast(settings):
    async def body():
        controller = FakeController(make_state(status="idle"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()

            controller.state = make_state(status="printing", filename="boot.gcode")
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["print_started"]
            assert items[0]["severity"] == "info"
            assert items[0]["title"] == "Druck gestartet"
            assert "boot.gcode" in items[0]["message"]
            assert "demo" not in items[0]["data"]
            assert items[0]["read"] is False
            assert len(controller.bus.events) == 1
            event = controller.bus.events[0]
            assert event["type"] == "notification"
            assert event["data"]["unread"] == 1
            assert event["data"]["notification"]["kind"] == "print_started"

            controller.state = make_state(status="paused", filename="boot.gcode")
            await svc.poll_once()
            controller.state = make_state(status="printing", filename="boot.gcode")
            await svc.poll_once()  # Fortsetzen ist kein neuer Start
            controller.state = make_state(status="finished", filename="boot.gcode")
            await svc.poll_once()

            kinds = await _kinds(svc)
            assert kinds == ["print_finished", "print_paused", "print_started"]
            finished = (await svc.list())["notifications"][0]
            assert finished["title"] == "Druck abgeschlossen"
            assert finished["severity"] == "info"
            paused = (await svc.list())["notifications"][1]
            assert paused["title"] == "Druck pausiert"
            assert paused["severity"] == "warn"
            assert len(controller.bus.events) == 3
            assert [e["data"]["unread"] for e in controller.bus.events] == [1, 2, 3]

    asyncio.run(body())


def test_print_failed_uses_error_text(settings):
    async def body():
        controller = FakeController(make_state(status="printing", filename="teil.gcode"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            err = PrinterError(code=99999, message="Filament gerissen")
            controller.state = make_state(
                status="error", filename="teil.gcode", error=err
            )
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            kinds = [i["kind"] for i in items]
            assert "print_failed" in kinds
            assert "error_code" in kinds
            failed = next(i for i in items if i["kind"] == "print_failed")
            assert failed["severity"] == "error"
            assert failed["title"] == "Druck fehlgeschlagen"
            assert "Filament gerissen" in failed["message"]
            assert "teil.gcode" in failed["message"]
            assert "ace_error" not in kinds

    asyncio.run(body())


def test_demo_events_are_marked_as_demo(settings):
    async def body():
        controller = FakeController(make_state(source="demo", status="idle"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            controller.state = make_state(
                source="demo", status="printing", filename="demo.gcode"
            )
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert len(items) == 1
            assert items[0]["kind"] == "print_started"
            assert items[0]["data"]["demo"] is True
            assert items[0]["data"]["filename"] == "demo.gcode"

    asyncio.run(body())


def test_offline_online_transitions(settings):
    async def body():
        controller = FakeController(make_state(status="idle", online=True))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            controller.state = make_state(status="offline", online=None)
            await svc.poll_once()
            controller.state = make_state(status="idle", online=True)
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["printer_online", "printer_offline"]
            assert items[0]["severity"] == "info"
            assert items[1]["severity"] == "warn"

    asyncio.run(body())


def test_error_code_and_ace_error(settings):
    async def body():
        controller = FakeController(make_state(status="printing"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()

            controller.state = make_state(
                status="printing",
                error=PrinterError(code=11801, message="Spaghetti erkannt", active=True),
            )
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["error_code"]
            assert items[0]["title"] == "Fehlercode erkannt"
            assert items[0]["message"] == "Fehlercode 11801: Spaghetti erkannt"
            assert items[0]["data"]["code"] == 11801
            assert "ace_error" not in [i["kind"] for i in items]

            # Gleicher aktiver Fehler: kein neuer Alarm
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 1

            # ACE-Code: error_code + ace_error
            controller.state = make_state(
                status="printing",
                error=PrinterError(code=11503, message="ACE Fehler", active=True),
            )
            await svc.poll_once()
            kinds = await _kinds(svc)
            assert kinds.count("ace_error") == 1
            assert kinds.count("error_code") == 2
            ace = next(
                i for i in (await svc.list())["notifications"] if i["kind"] == "ace_error"
            )
            assert ace["title"] == "ACE meldet einen Fehler"
            assert ace["severity"] == "error"
            assert ace["message"] == (
                "Der ACE meldet einen Fehler (Code 11503). "
                "Bitte ACE prüfen und ggf. neu starten."
            )
            assert ace["data"]["code"] == 11503

            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 3

            # Fehler inaktiv, danach wieder aktiv -> erneut Alarm
            controller.state = make_state(
                status="printing",
                error=PrinterError(code=11503, message="ACE Fehler", active=False),
            )
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 3
            controller.state = make_state(
                status="printing",
                error=PrinterError(code=11503, message="ACE Fehler", active=True),
            )
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 5
            assert 10536 in ACE_ERROR_CODES and 11801 not in ACE_ERROR_CODES

    asyncio.run(body())


def test_cloud_lost_and_restored_only_live(settings):
    async def body():
        controller = FakeController(make_state(cloud="connected"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            controller.state = make_state(cloud="disconnected")
            await svc.poll_once()
            controller.state = make_state(cloud="disconnected")
            await svc.poll_once()
            controller.state = make_state(cloud="connected")
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["cloud_restored", "cloud_lost"]
            assert items[0]["severity"] == "info"
            assert items[1]["severity"] == "warn"

        demo_controller = FakeController(make_state(source="demo", cloud="connected"))
        async with service_ctx(settings, controller=demo_controller) as (db, svc):
            await db.execute("DELETE FROM notifications")
            await svc.poll_once()
            demo_controller.state = make_state(source="demo", cloud="disconnected")
            await svc.poll_once()
            assert await _kinds(svc) == []

    asyncio.run(body())


# ------------------------------------------------------------- Dauerprüfungen
def test_token_expired_dedupe_and_demo_ignored(settings):
    async def body():
        controller = FakeController()
        controller.token_store = FakeTokenStore("expired", "2026-01-01T00:00:00Z")
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["token_expired"]
            assert items[0]["title"] == "Token abgelaufen"
            assert items[0]["message"] == (
                "Der Anycubic Slicer-Token ist abgelaufen. "
                "Bitte in den Einstellungen erneuern."
            )
            # Neues Ablaufdatum = neuer Dedupe-Schlüssel
            controller.token_store.payload = {
                "state": "expired",
                "expires_at": "2026-02-01T00:00:00Z",
            }
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 2

        demo_controller = FakeController(make_state(source="demo"))
        demo_controller.token_store = FakeTokenStore("expired", "2026-01-01T00:00:00Z")
        async with service_ctx(settings, controller=demo_controller) as (db, svc):
            await db.execute("DELETE FROM notifications")
            await svc.poll_once()
            assert await _kinds(svc) == []

    asyncio.run(body())


def test_token_expired_reappears_after_resolution(settings):
    async def body():
        controller = FakeController()
        controller.token_store = FakeTokenStore("expired", "2026-01-01T00:00:00Z")
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == ["token_expired"]
            await svc.delete_all()
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == []
            # Kurz nicht lesbarer Status darf die Dedupe-Marke nicht löschen.
            controller.token_store = None
            await svc.poll_once()
            await svc.wait_pending()
            controller.token_store = FakeTokenStore("expired", "2026-01-01T00:00:00Z")
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == []
            # Token erneuert → Bedingung weg → Marke wird bereinigt.
            controller.token_store = FakeTokenStore("valid", "2026-02-01T00:00:00Z")
            await svc.poll_once()
            await svc.wait_pending()
            # Erneut abgelaufen → neue Meldung ist erlaubt.
            controller.token_store = FakeTokenStore("expired", "2026-01-01T00:00:00Z")
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == ["token_expired"]

    asyncio.run(body())


def test_due_notifications_mark_demo_data(settings):
    async def body():
        controller = FakeController(make_state(source="demo", status="idle"))
        task = {
            "id": 1,
            "name": "Düse reinigen",
            "last_done_at": None,
            "interval_hours": 1.0,
            "interval_days": None,
            "due_reasons": ["Druckstunden-Intervall erreicht"],
        }
        maintenance = FakeMaintenance([task])
        async with service_ctx(
            settings, controller=controller, maintenance=maintenance
        ) as (db, svc):
            now = "2026-12-29T10:00:00+00:00"
            await db.execute(
                "INSERT INTO queue_items(position, source, filename, status, ended_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (1, "local", "boot.gcode", "waiting_plate", now, now),
            )
            await svc.poll_once()
            await svc.wait_pending()
            items = (await svc.list())["notifications"]
            by_kind = {item["kind"]: item for item in items}
            assert by_kind["maintenance_due"]["data"]["demo"] is True
            assert by_kind["queue_waiting_plate"]["data"]["demo"] is True

    asyncio.run(body())


def test_waiting_plate_dedupe(settings):
    async def body():
        async with service_ctx(settings) as (db, svc):
            now = "2026-12-29T10:00:00+00:00"
            item_id = await db.execute(
                "INSERT INTO queue_items(position, source, filename, status, ended_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (1, "local", "boot.gcode", "waiting_plate", now, now),
            )
            await svc.poll_once()
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["queue_waiting_plate"]
            assert items[0]["title"] == "Warteschlange wartet auf Druckplattenreinigung"
            assert items[0]["message"] == (
                "Der Druck ‚boot.gcode‘ ist fertig. Bitte Druckplatte reinigen "
                "und in der Warteschlange freigeben."
            )
            assert items[0]["data"] == {
                "queue_item_id": item_id,
                "filename": "boot.gcode",
            }
            # Neuer Auftrag -> neue Meldung
            await db.execute(
                "INSERT INTO queue_items(position, source, filename, status, ended_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (2, "local", "zweiter.gcode", "waiting_plate", now, now),
            )
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 2

    asyncio.run(body())


def test_filament_shortage_dedupe(settings):
    async def body():
        async with service_ctx(settings) as (db, svc):
            now = "2026-12-29T10:00:00+00:00"
            check = {
                "ok": False,
                "warnings": ["Restmenge zu klein: 10 g vorhanden, 20 g nötig"],
                "items": [{"ok": False, "reason": "Restmenge zu klein"}],
            }
            item_id = await db.execute(
                "INSERT INTO queue_items(position, source, filename, status, check_json, created_at) "
                "VALUES (?, ?, ?, 'queued', ?, ?)",
                (1, "local", "groß.gcode", json.dumps(check), now),
            )
            await svc.poll_once()
            await svc.poll_once()
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["filament_shortage"]
            assert items[0]["title"] == "Filament reicht nicht"
            assert items[0]["message"] == (
                "Auftrag ‚groß.gcode‘: Restmenge zu klein: 10 g vorhanden, 20 g nötig"
            )
            assert items[0]["data"]["queue_item_id"] == item_id

            # Geänderte Warnung -> neuer Dedupe-Schlüssel
            changed = {"ok": False, "warnings": ["Material passt nicht"], "items": []}
            await db.execute(
                "UPDATE queue_items SET check_json = ? WHERE id = ?",
                (json.dumps(changed), item_id),
            )
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 2

            # ok=True -> keine weitere Meldung
            await db.execute(
                "UPDATE queue_items SET check_json = ? WHERE id = ?",
                (json.dumps({"ok": True, "warnings": [], "items": []}), item_id),
            )
            await svc.poll_once()
            assert len((await svc.list())["notifications"]) == 2

    asyncio.run(body())


def test_filament_low_transition(settings):
    async def body():
        async with service_ctx(settings) as (db, svc):
            now = "2026-12-29T10:00:00+00:00"
            # Baseline: noch keine Spule
            await svc.poll_once(make_state())
            assert await _kinds(svc) == []

            spool_id = await db.execute(
                "INSERT INTO spools(code, material, color_name, net_weight_g, remaining_g, "
                "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                ("SP-0001", "PLA", "Orange", 1000, 100, now, now),
            )
            await svc.poll_once(make_state())
            await svc.poll_once(make_state())
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["filament_low"]
            assert items[0]["title"] == "Filamentbestand niedrig"
            assert "SP-0001" in items[0]["message"]
            assert "PLA" in items[0]["message"]
            assert "100 g" in items[0]["message"]
            assert items[0]["data"]["spool_id"] == spool_id
            assert items[0]["data"]["code"] == "SP-0001"

            # Wieder aufgefüllt -> Übergang zurück; danach erneut niedrig
            await db.execute(
                "UPDATE spools SET remaining_g = 700 WHERE id = ?", (spool_id,)
            )
            await svc.poll_once(make_state())
            assert len((await svc.list())["notifications"]) == 1
            await db.execute(
                "UPDATE spools SET remaining_g = 25 WHERE id = ?", (spool_id,)
            )
            await svc.poll_once(make_state())
            assert len((await svc.list())["notifications"]) == 2

        # Baseline mit bereits niedriger Spule: erster Poll schweigt
        async with service_ctx(settings) as (db, svc):
            await db.execute("DELETE FROM notifications")
            await svc.poll_once(make_state())
            await svc.poll_once(make_state())
            assert await _kinds(svc) == []

    asyncio.run(body())


def test_maintenance_due_dedupe(settings):
    async def body():
        maintenance = FakeMaintenance(
            [
                {
                    "id": 3,
                    "name": "Druckbett reinigen",
                    "last_done_at": None,
                    "interval_hours": None,
                    "interval_days": 7,
                    "due_reasons": ["Zeitintervall erreicht"],
                }
            ]
        )
        async with service_ctx(settings, maintenance=maintenance) as (_, svc):
            await svc.poll_once(make_state())
            await svc.poll_once(make_state())
            items = (await svc.list())["notifications"]
            assert [i["kind"] for i in items] == ["maintenance_due"]
            assert items[0]["title"] == "Wartung fällig"
            assert items[0]["message"] == (
                "Wartung ‚Druckbett reinigen‘ ist fällig: Zeitintervall erreicht."
            )
            assert items[0]["data"] == {"task_id": 3, "name": "Druckbett reinigen"}

            maintenance.tasks[0]["last_done_at"] = "2026-12-01T10:00:00+00:00"
            await svc.poll_once(make_state())
            assert len((await svc.list())["notifications"]) == 2

            maintenance.fail = True
            await svc.poll_once(make_state())
            assert len((await svc.list())["notifications"]) == 2

    asyncio.run(body())


# ------------------------------------------------------------------- CRUD
def test_unread_list_read_delete(settings):
    async def body():
        async with service_ctx(settings) as (_, svc):
            first = await svc._emit("a", "info", "Erste", "Text 1")
            second = await svc._emit("b", "warn", "Zweite", "Text 2", data={"x": 1})
            assert first is not None and second is not None
            await svc.wait_pending()

            listing = await svc.list()
            assert listing["unread"] == 2
            assert listing["total"] == 2
            assert [n["id"] for n in listing["notifications"]] == [
                second["id"],
                first["id"],
            ]
            assert listing["notifications"][0]["data"] == {"x": 1}

            unread_only = await svc.list(unread_only=True)
            assert unread_only["total"] == 2

            res = await svc.mark_read(first["id"])
            assert res["notification"]["read"] is True
            assert res["unread"] == 1
            assert await svc.unread_count() == 1
            filtered = await svc.list(unread_only=True)
            assert filtered["total"] == 1
            assert filtered["notifications"][0]["id"] == second["id"]

            with pytest.raises(NotificationError) as excinfo:
                await svc.mark_read(99999)
            assert excinfo.value.status_code == 404
            assert excinfo.value.message == "Meldung nicht gefunden."

            res = await svc.mark_all_read()
            assert res == {
                "ok": True,
                "message": "Alle Meldungen als gelesen markiert.",
                "unread": 0,
            }
            assert await svc.unread_count() == 0

            res = await svc.delete(first["id"])
            assert res["ok"] is True
            assert res["message"] == "Meldung gelöscht."
            assert res["unread"] == 0
            with pytest.raises(NotificationError) as excinfo:
                await svc.delete(first["id"])
            assert excinfo.value.status_code == 404

            res = await svc.delete_all()
            assert res == {"ok": True, "message": "Meldungen gelöscht.", "unread": 0}
            assert (await svc.list())["total"] == 0

            with pytest.raises(NotificationError):
                await svc.list(limit=0)
            with pytest.raises(NotificationError):
                await svc.list(offset=-1)

    asyncio.run(body())


# ------------------------------------------------------------- Einstellungen
def test_settings_defaults_and_secret_handling(settings, caplog):
    caplog.set_level(logging.WARNING)
    token = "123456789:SUPERSECRETTOKENVALUE1234567890"
    password = "SMTP-GEHEIM-PASSWORT-123"

    async def body():
        async with service_ctx(settings) as (db, svc):
            defaults = await svc.get_settings()
            assert defaults == {
                "telegram": {
                    "enabled": False,
                    "chat_id": "",
                    "token_configured": False,
                },
                "smtp": {
                    "enabled": False,
                    "host": "",
                    "port": 587,
                    "security": "starttls",
                    "username": "",
                    "from": "",
                    "to": "",
                    "password_configured": False,
                },
                "browser_note": (
                    "Browser-Benachrichtigungen werden im Browser aktiviert und funktionieren "
                    "nur bei geöffneter Seite (kein Hintergrund-Push)."
                ),
                "untested_note": (
                    "Telegram und E-Mail sind optional und im Projekt nicht gegen echte Dienste getestet."
                ),
            }

            # Aktivieren ohne Zugangsdaten wird abgelehnt
            with pytest.raises(NotificationError) as excinfo:
                await svc.update_settings(
                    {"telegram_enabled": True, "telegram_chat_id": "12345"}
                )
            assert excinfo.value.message == (
                "Telegram ist nicht vollständig eingerichtet (Bot-Token und Chat-ID nötig)."
            )
            assert excinfo.value.status_code == 400

            res = await svc.update_settings(
                {"telegram_token": token, "telegram_chat_id": "12345"}
            )
            assert res["telegram"]["token_configured"] is True
            assert token not in json.dumps(res)
            secret_path = settings.data_dir / "secrets" / "telegram_token.txt"
            assert secret_path.exists()
            assert secret_path.read_text(encoding="utf-8").strip() == token

            res = await svc.update_settings({"telegram_enabled": True})
            assert res["telegram"]["enabled"] is True
            assert token not in json.dumps(res)

            # Token löschen, während aktiviert -> Fehler, Datei bleibt
            with pytest.raises(NotificationError) as excinfo:
                await svc.update_settings({"telegram_token_clear": True})
            assert excinfo.value.message == (
                "Telegram ist nicht vollständig eingerichtet (Bot-Token und Chat-ID nötig)."
            )
            assert secret_path.exists()

            res = await svc.update_settings(
                {"telegram_enabled": False, "telegram_token_clear": True}
            )
            assert res["telegram"]["token_configured"] is False
            assert res["telegram"]["enabled"] is False
            assert not secret_path.exists()

            # SMTP
            with pytest.raises(NotificationError) as excinfo:
                await svc.update_settings({"smtp_enabled": True})
            assert excinfo.value.message == (
                "E-Mail ist nicht vollständig eingerichtet (SMTP-Host, Absender und Empfänger nötig)."
            )

            res = await svc.update_settings(
                {
                    "smtp_host": "smtp.example.test",
                    "smtp_from": "kobra@example.test",
                    "smtp_to": "empfänger@example.test",
                    "smtp_port": 465,
                    "smtp_security": "ssl",
                }
            )
            assert res["smtp"]["port"] == 465
            assert res["smtp"]["security"] == "ssl"
            assert res["smtp"]["password_configured"] is False
            res = await svc.update_settings({"smtp_enabled": True})
            assert res["smtp"]["enabled"] is True

            # Benutzername ohne Passwort -> Fehler
            with pytest.raises(NotificationError) as excinfo:
                await svc.update_settings({"smtp_username": "mailuser"})
            assert excinfo.value.message == "Für den SMTP-Benutzer fehlt das Passwort."
            assert (await svc.get_settings())["smtp"]["username"] == ""

            res = await svc.update_settings(
                {"smtp_username": "mailuser", "smtp_password": password}
            )
            assert res["smtp"]["password_configured"] is True
            assert res["smtp"]["username"] == "mailuser"
            assert password not in json.dumps(res)
            pw_path = settings.data_dir / "secrets" / "smtp_password.txt"
            assert pw_path.exists()
            assert pw_path.read_text(encoding="utf-8").strip() == password

            with pytest.raises(NotificationError) as excinfo:
                await svc.update_settings({"smtp_password_clear": True})
            assert excinfo.value.message == "Für den SMTP-Benutzer fehlt das Passwort."
            assert pw_path.exists()

            res = await svc.update_settings(
                {"smtp_password_clear": True, "smtp_username": ""}
            )
            assert res["smtp"]["password_configured"] is False
            assert not pw_path.exists()

            # Leeres Passwortfeld ändert nichts
            await svc.update_settings({"smtp_password": password})
            await svc.update_settings({"smtp_password": "", "smtp_host": "smtp2.example.test"})
            assert (await svc.get_settings())["smtp"]["password_configured"] is True
            assert await svc._smtp_config() is not None

            # In der Datenbank stehen keine Secrets
            rows = await db.fetchall("SELECT key, value FROM settings")
            dump = json.dumps(rows, ensure_ascii=False)
            assert token not in dump
            assert password not in dump

    asyncio.run(body())
    assert token not in caplog.text
    assert password not in caplog.text


def test_settings_validation_errors(settings):
    async def body():
        async with service_ctx(settings) as (_, svc):
            cases = [
                ({"telegram_enabled": "ja"}, "telegram_enabled muss true oder false sein."),
                ({"telegram_chat_id": 123}, "Ungültiger Wert."),
                ({"telegram_chat_id": "chat id!"}, "Chat-ID ist ungültig."),
                ({"smtp_enabled": "ja"}, "smtp_enabled muss true oder false sein."),
                ({"smtp_port": 0}, "SMTP-Port muss zwischen 1 und 65535 liegen."),
                ({"smtp_port": 70000}, "SMTP-Port muss zwischen 1 und 65535 liegen."),
                ({"smtp_port": "587"}, "SMTP-Port muss zwischen 1 und 65535 liegen."),
                ({"smtp_port": True}, "SMTP-Port muss zwischen 1 und 65535 liegen."),
                ({"smtp_security": "tls"}, "Verschlüsselung muss starttls, ssl oder none sein."),
                ({"smtp_from": "keine-mail"}, "E-Mail-Adresse ist ungültig."),
                ({"smtp_to": "a b@example.test"}, "E-Mail-Adresse ist ungültig."),
                ({"smtp_host": 5}, "Ungültiger Wert."),
                ({"telegram_token_clear": "ja"}, "telegram_token_clear muss true oder false sein."),
                ({"smtp_password_clear": 1}, "smtp_password_clear muss true oder false sein."),
            ]
            for payload, message in cases:
                with pytest.raises(NotificationError) as excinfo:
                    await svc.update_settings(payload)
                assert excinfo.value.message == message, payload
                assert excinfo.value.status_code == 400

            # Gültige Chat-ID mit @ und gültige E-Mail bleiben erlaubt
            res = await svc.update_settings(
                {"telegram_chat_id": "@mein_kanal", "smtp_to": "ok@example.test"}
            )
            assert res["telegram"]["chat_id"] == "@mein_kanal"
            assert res["smtp"]["to"] == "ok@example.test"

    asyncio.run(body())


# --------------------------------------------------------------- Testnachricht
def test_send_test_message(settings):
    async def body():
        tg = RecordingSender()
        mail = RecordingSender()
        async with service_ctx(settings, telegram_sender=tg, email_sender=mail) as (_, svc):
            with pytest.raises(NotificationError) as excinfo:
                await svc.send_test("telegram")
            assert excinfo.value.message == "Telegram ist nicht vollständig eingerichtet."
            assert excinfo.value.status_code == 400
            with pytest.raises(NotificationError) as excinfo:
                await svc.send_test("email")
            assert excinfo.value.message == "E-Mail ist nicht vollständig eingerichtet."
            with pytest.raises(NotificationError) as excinfo:
                await svc.send_test("sms")
            assert excinfo.value.message == "Unbekannter Kanal."

            await svc.update_settings(
                {"telegram_token": "123456:ABCDEF", "telegram_chat_id": "999"}
            )
            res = await svc.send_test("telegram")
            assert res == {"ok": True, "message": "Testnachricht gesendet."}
            assert len(tg.calls) == 1
            config, text = tg.calls[0]
            assert config == {"token": "123456:ABCDEF", "chat_id": "999"}
            assert text == "Kobra S1 Control Center: Testnachricht."

            tg.fail = True
            with pytest.raises(NotificationError) as excinfo:
                await svc.send_test("telegram")
            assert excinfo.value.status_code == 502
            assert excinfo.value.message == "Testnachricht konnte nicht gesendet werden."
            assert "ABCDEF" not in excinfo.value.message

            await svc.update_settings(
                {
                    "smtp_host": "smtp.example.test",
                    "smtp_from": "a@example.test",
                    "smtp_to": "b@example.test",
                }
            )
            res = await svc.send_test("email")
            assert res["ok"] is True
            assert len(mail.calls) == 1
            cfg, text = mail.calls[0]
            assert cfg["host"] == "smtp.example.test"
            assert cfg["port"] == 587
            assert cfg["security"] == "starttls"
            assert cfg["username"] == ""
            assert cfg["from_addr"] == "a@example.test"
            assert cfg["to_addr"] == "b@example.test"
            assert text == "Kobra S1 Control Center: Testnachricht."

    asyncio.run(body())


# ------------------------------------------------------------------ Zustellung
def test_disabled_channels_never_call_senders(settings):
    async def body():
        tg = RecordingSender()
        mail = RecordingSender()
        async with service_ctx(settings, telegram_sender=tg, email_sender=mail) as (_, svc):
            await svc._emit("test", "info", "Titel", "Inhalt")
            await svc.wait_pending()
            assert tg.calls == []
            assert mail.calls == []
            item = (await svc.list())["notifications"][0]
            assert item["delivery"] == {"telegram": "disabled", "email": "disabled"}

    asyncio.run(body())


def test_external_delivery_sent_failed_and_demo_marker(settings, caplog):
    caplog.set_level(logging.WARNING)
    token = "987654321:TOKENGEHEIMWERT1234567890AB"
    password = "MAILGEHEIM123"
    tg = RecordingSender()
    mail = RecordingSender()

    async def body():
        controller = FakeController(make_state(source="demo", status="idle"))
        async with service_ctx(
            settings,
            controller=controller,
            telegram_sender=tg,
            email_sender=mail,
        ) as (_, svc):
            await svc.update_settings(
                {
                    "telegram_token": token,
                    "telegram_chat_id": "4242",
                    "telegram_enabled": True,
                    "smtp_host": "smtp.example.test",
                    "smtp_username": "mailuser",
                    "smtp_password": password,
                    "smtp_from": "a@example.test",
                    "smtp_to": "b@example.test",
                    "smtp_enabled": True,
                }
            )
            await svc.poll_once()
            controller.state = make_state(
                source="demo", status="printing", filename="demo.gcode"
            )
            await svc.poll_once()
            await svc.wait_pending()

            assert len(tg.calls) == 1
            assert len(mail.calls) == 1
            tg_cfg, tg_text = tg.calls[0]
            mail_cfg, mail_text = mail.calls[0]
            assert tg_cfg == {"token": token, "chat_id": "4242"}
            assert mail_cfg["host"] == "smtp.example.test"
            assert mail_cfg["username"] == "mailuser"
            assert mail_cfg["password"] == password
            assert "Demo-Modus: simuliert" in tg_text
            assert "Demo-Modus: simuliert" in mail_text
            assert "Druck gestartet" in tg_text
            item = (await svc.list())["notifications"][0]
            assert item["delivery"] == {"telegram": "sent", "email": "sent"}

            # Fehler beim Senden -> failed, keine Secrets im Log
            tg.fail = True
            mail.fail = True
            controller.state = make_state(
                source="demo", status="finished", filename="demo.gcode"
            )
            await svc.poll_once()
            await svc.wait_pending()
            items = (await svc.list())["notifications"]
            assert items[0]["kind"] == "print_finished"
            assert items[0]["delivery"] == {"telegram": "failed", "email": "failed"}

    asyncio.run(body())
    assert token not in caplog.text
    assert password not in caplog.text


def test_delivery_not_configured_status(settings):
    async def body():
        tg = RecordingSender()
        mail = RecordingSender()
        async with service_ctx(settings, telegram_sender=tg, email_sender=mail) as (db, svc):
            # Absichtlich inkonsistent direkt in die DB geschrieben
            await db.set_setting("notify_telegram_enabled", "1")
            await db.set_setting("notify_smtp_enabled", "1")
            await svc._emit("test", "warn", "Titel", "Inhalt")
            await svc.wait_pending()
            item = (await svc.list())["notifications"][0]
            assert item["delivery"] == {
                "telegram": "not_configured",
                "email": "not_configured",
            }
            assert tg.calls == [] and mail.calls == []

    asyncio.run(body())


def test_broadcast_failure_does_not_block(settings):
    async def body():
        controller = FakeController()
        controller.bus = FakeBus(fail=True)
        async with service_ctx(settings, controller=controller) as (_, svc):
            item = await svc._emit("test", "info", "Titel", "Inhalt")
            assert item is not None
            await svc.wait_pending()
            assert (await svc.list())["total"] == 1

    asyncio.run(body())


def test_deleted_dedupe_notification_not_recreated_until_condition_resolves(settings):
    async def body():
        controller = FakeController(make_state(source="demo", status="idle"))
        task = {
            "id": 1,
            "name": "Düse reinigen",
            "last_done_at": "2026-01-01T00:00:00+00:00",
            "interval_hours": 1.0,
            "interval_days": None,
            "due_reasons": ["Druckstunden-Intervall erreicht"],
        }
        maintenance = FakeMaintenance([task])
        async with service_ctx(
            settings, controller=controller, maintenance=maintenance
        ) as (_, svc):
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == ["maintenance_due"]
            await svc.delete_all()
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == []
            # Bedingung behoben (nicht mehr fällig) → Dedupe-Marke wird bereinigt
            maintenance.tasks = []
            await svc.poll_once()
            await svc.wait_pending()
            # Erneut fällig → neue Meldung ist erlaubt
            maintenance.tasks = [task]
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == ["maintenance_due"]

    asyncio.run(body())


def test_reset_baselines_avoids_false_transition_alarm(settings):
    async def body():
        controller = FakeController(make_state(status="printing", filename="a.gcode"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            await svc.poll_once()
            await svc.wait_pending()
            controller.state = make_state(status="finished", filename="a.gcode")
            svc.reset_baselines()
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == []
            controller.state = make_state(status="printing", filename="b.gcode")
            await svc.poll_once()
            await svc.wait_pending()
            assert await _kinds(svc) == ["print_started"]

    asyncio.run(body())


def test_start_stop_loop(settings):
    async def body():
        controller = FakeController(make_state(status="idle"))
        async with service_ctx(settings, controller=controller) as (_, svc):
            svc.interval = 0.02
            await svc.start(controller)
            await asyncio.sleep(0.08)
            assert await _kinds(svc) == []
            controller.state = make_state(status="printing", filename="loop.gcode")
            await asyncio.sleep(0.2)
            await svc.stop()
            assert await _kinds(svc) == ["print_started"]
            assert svc._task is None

    asyncio.run(body())
