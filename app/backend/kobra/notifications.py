"""Benachrichtigungen (Welle 5).

In-App-Meldungen in SQLite, optionale Zustellung an Telegram und E-Mail.
Regeln:
- Tokens und Passwörter liegen nur in data/secrets/ (Rechte 0600), nie in
  der Datenbank, nie in Antworten und nie in Logs.
- Demo-Werte sind simuliert und werden als Demo gekennzeichnet.
- Externe Zustellung ist optional; Standard-Sender nutzen aiohttp (Telegram)
  und smtplib (E-Mail). Tests injizieren Attrappen ohne Netzwerk.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import re
import smtplib
import sqlite3
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import aiohttp

logger = logging.getLogger("kobra.notifications")

TELEGRAM_FILENAME = "telegram_token.txt"
SMTP_PASSWORD_FILENAME = "smtp_password.txt"

# Fehlercodes, die in der Fehlercodetabelle der Anycubic-Bibliothek dem ACE
# zugeordnet sind (reference/anycubic-cloud-api, const/error_codes.py).
ACE_ERROR_CODES = frozenset(
    {
        10403,
        10536,
        11503,
        11505,
        11506,
        11509,
        11513,
        11517,
        11520,
        11521,
        11524,
        11525,
        11527,
        11529,
        11530,
        11531,
    }
)

SETTING_KEYS = (
    "notify_telegram_enabled",
    "notify_telegram_chat_id",
    "notify_smtp_enabled",
    "notify_smtp_host",
    "notify_smtp_port",
    "notify_smtp_security",
    "notify_smtp_username",
    "notify_smtp_from",
    "notify_smtp_to",
)

_CHAT_ID_RE = re.compile(r"^@?[A-Za-z0-9_-]{1,64}$")
_SECURITY_VALUES = ("starttls", "ssl", "none")
_TEST_TEXT = "Kobra S1 Control Center: Testnachricht."


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _is_low_spool(row: dict[str, Any]) -> bool:
    """Gleiche Regel wie filament.py::_is_low."""
    remaining = _num(row.get("remaining_g"))
    if remaining is None:
        return False
    net = _num(row.get("net_weight_g"))
    if net is not None and net > 0 and remaining <= 0.15 * net:
        return True
    return remaining <= 30.0


class NotificationError(Exception):
    """Benachrichtigungsfehler mit deutscher Meldung und HTTP-Status."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ------------------------------------------------------------ Standard-Sender
def _send_email_sync(config: dict[str, Any], text: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Kobra S1 Control Center"
    msg["From"] = config["from_addr"]
    msg["To"] = config["to_addr"]
    msg.set_content(text)

    host = config["host"]
    port = int(config["port"])
    security = config.get("security") or "starttls"
    username = config.get("username") or ""
    password = config.get("password") or ""

    if security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=15)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
    try:
        if security == "starttls":
            server.ehlo()
            server.starttls()
            server.ehlo()
        if username:
            server.login(username, password)
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:  # noqa: BLE001 - Aufräumen darf Fehler nicht verdecken
            pass


async def default_telegram_sender(config: dict[str, Any], text: str) -> None:
    """Sendet über die Telegram-Bot-API. Fehler enthalten kein Token."""
    token = config["token"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            url, json={"chat_id": config["chat_id"], "text": text}
        ) as response:
            if response.status != 200:
                raise RuntimeError("Telegram antwortete mit Fehlerstatus.")
            payload = await response.json(content_type=None)
            if not isinstance(payload, dict) or payload.get("ok") is not True:
                raise RuntimeError("Telegram hat die Nachricht abgelehnt.")


async def default_email_sender(config: dict[str, Any], text: str) -> None:
    await asyncio.to_thread(_send_email_sync, config, text)


class NotificationService:
    """Meldungen, Übergangserkennung und optionale externe Zustellung."""

    def __init__(
        self,
        db: Any,
        settings: Any,
        controller: Any = None,
        maintenance: Any = None,
        telegram_sender: Any = None,
        email_sender: Any = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.controller = controller
        self.maintenance = maintenance
        self._telegram_sender = telegram_sender or default_telegram_sender
        self._email_sender = email_sender or default_email_sender

        self.interval = 1.5
        self._task: asyncio.Task | None = None
        self._pending: set[asyncio.Task] = set()

        # Übergangs-Baselines (in-memory; Dedupe-Alarme liegen in der DB)
        self._state_baseline = False
        self._last_source: str | None = None
        self._last_status: str | None = None
        self._last_online: bool | None = None
        self._last_error_sig: tuple[int | None, str | None] | None = None
        self._last_cloud: str | None = None
        self._low_spools: set[int] | None = None

        data_dir = Path(settings.data_dir)
        self._secrets_dir = data_dir / "secrets"
        self._telegram_token_path = self._secrets_dir / TELEGRAM_FILENAME
        self._smtp_password_path = self._secrets_dir / SMTP_PASSWORD_FILENAME

    # -------------------------------------------------------------- Lebenszyklus
    async def start(self, controller: Any = None, maintenance: Any = None) -> None:
        if controller is not None:
            self.controller = controller
        if maintenance is not None:
            self.maintenance = maintenance
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        pending = list(self._pending)
        for item in pending:
            if not item.done():
                item.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._pending.clear()

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.interval)
                try:
                    await self.poll_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - Loop darf App nie stören
                    logger.debug(
                        "Benachrichtigungsprüfung übersprungen: %s", type(exc).__name__
                    )
        except asyncio.CancelledError:
            return

    # ------------------------------------------------------------ Secret-Dateien
    def _ensure_secrets_dir(self) -> None:
        self._secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._secrets_dir, 0o700)
        except OSError:
            pass

    def _write_secret(self, path: Path, value: str) -> None:
        self._ensure_secrets_dir()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(value + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _read_secret(self, path: Path) -> str | None:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        text = raw.strip()
        return text or None

    def _clear_secret(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    # ---------------------------------------------------------------- Einstellungen
    async def _load_values(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        tg_enabled = await self.db.get_setting("notify_telegram_enabled")
        data["telegram_enabled"] = tg_enabled == "1"
        data["telegram_chat_id"] = (
            await self.db.get_setting("notify_telegram_chat_id") or ""
        )

        smtp_enabled = await self.db.get_setting("notify_smtp_enabled")
        data["smtp_enabled"] = smtp_enabled == "1"
        data["smtp_host"] = await self.db.get_setting("notify_smtp_host") or ""
        raw_port = await self.db.get_setting("notify_smtp_port")
        port = 587
        if raw_port is not None and str(raw_port).strip():
            try:
                parsed = int(str(raw_port).strip())
                if 1 <= parsed <= 65535:
                    port = parsed
            except ValueError:
                port = 587
        data["smtp_port"] = port
        security = (await self.db.get_setting("notify_smtp_security") or "starttls").strip().lower()
        if security not in _SECURITY_VALUES:
            security = "starttls"
        data["smtp_security"] = security
        data["smtp_username"] = await self.db.get_setting("notify_smtp_username") or ""
        data["smtp_from"] = await self.db.get_setting("notify_smtp_from") or ""
        data["smtp_to"] = await self.db.get_setting("notify_smtp_to") or ""
        return data

    async def get_settings(self) -> dict[str, Any]:
        values = await self._load_values()
        return {
            "telegram": {
                "enabled": bool(values["telegram_enabled"]),
                "chat_id": values["telegram_chat_id"],
                "token_configured": self._read_secret(self._telegram_token_path) is not None,
            },
            "smtp": {
                "enabled": bool(values["smtp_enabled"]),
                "host": values["smtp_host"],
                "port": int(values["smtp_port"]),
                "security": values["smtp_security"],
                "username": values["smtp_username"],
                "from": values["smtp_from"],
                "to": values["smtp_to"],
                "password_configured": self._read_secret(self._smtp_password_path) is not None,
            },
            "browser_note": (
                "Browser-Benachrichtigungen werden im Browser aktiviert und funktionieren "
                "nur bei geöffneter Seite (kein Hintergrund-Push)."
            ),
            "untested_note": (
                "Telegram und E-Mail sind optional und im Projekt nicht gegen echte Dienste getestet."
            ),
        }

    @staticmethod
    def _clean_email(value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise NotificationError("E-Mail-Adresse ist ungültig.")
        text = value.strip()
        if text and (
            "@" not in text or any(ch.isspace() for ch in text) or len(text) > 255
        ):
            raise NotificationError("E-Mail-Adresse ist ungültig.")
        return text

    async def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise NotificationError("Ungültige Anfrage.")
        current = await self._load_values()
        new = dict(current)

        telegram_token: str | None = None
        telegram_clear = False
        smtp_password: str | None = None
        smtp_clear = False

        if "telegram_enabled" in payload:
            value = payload["telegram_enabled"]
            if not isinstance(value, bool):
                raise NotificationError("telegram_enabled muss true oder false sein.")
            new["telegram_enabled"] = value

        if "telegram_chat_id" in payload:
            value = payload["telegram_chat_id"]
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise NotificationError("Ungültiger Wert.")
            value = value.strip()
            if value and not _CHAT_ID_RE.match(value):
                raise NotificationError("Chat-ID ist ungültig.")
            new["telegram_chat_id"] = value

        if "telegram_token_clear" in payload:
            value = payload["telegram_token_clear"]
            if not isinstance(value, bool):
                raise NotificationError("telegram_token_clear muss true oder false sein.")
            telegram_clear = value

        if "telegram_token" in payload:
            value = payload["telegram_token"]
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise NotificationError("Ungültiger Wert.")
            value = value.strip()
            if len(value) > 512:
                raise NotificationError("Bot-Token ist zu lang.")
            if value:
                telegram_token = value

        if "smtp_enabled" in payload:
            value = payload["smtp_enabled"]
            if not isinstance(value, bool):
                raise NotificationError("smtp_enabled muss true oder false sein.")
            new["smtp_enabled"] = value

        if "smtp_host" in payload:
            value = payload["smtp_host"]
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise NotificationError("Ungültiger Wert.")
            value = value.strip()
            if len(value) > 255:
                raise NotificationError("SMTP-Host ist zu lang.")
            new["smtp_host"] = value

        if "smtp_port" in payload:
            value = payload["smtp_port"]
            if isinstance(value, bool) or not isinstance(value, int):
                raise NotificationError(
                    "SMTP-Port muss zwischen 1 und 65535 liegen."
                )
            if not 1 <= value <= 65535:
                raise NotificationError(
                    "SMTP-Port muss zwischen 1 und 65535 liegen."
                )
            new["smtp_port"] = value

        if "smtp_security" in payload:
            value = payload["smtp_security"]
            if not isinstance(value, str):
                raise NotificationError(
                    "Verschlüsselung muss starttls, ssl oder none sein."
                )
            cleaned = value.strip().lower()
            if cleaned not in _SECURITY_VALUES:
                raise NotificationError(
                    "Verschlüsselung muss starttls, ssl oder none sein."
                )
            new["smtp_security"] = cleaned

        if "smtp_username" in payload:
            value = payload["smtp_username"]
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise NotificationError("Ungültiger Wert.")
            value = value.strip()
            if len(value) > 255:
                raise NotificationError("SMTP-Benutzername ist zu lang.")
            new["smtp_username"] = value

        if "smtp_from" in payload:
            new["smtp_from"] = self._clean_email(payload["smtp_from"])

        if "smtp_to" in payload:
            new["smtp_to"] = self._clean_email(payload["smtp_to"])

        if "smtp_password_clear" in payload:
            value = payload["smtp_password_clear"]
            if not isinstance(value, bool):
                raise NotificationError("smtp_password_clear muss true oder false sein.")
            smtp_clear = value

        if "smtp_password" in payload:
            value = payload["smtp_password"]
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise NotificationError("Ungültiger Wert.")
            if len(value) > 512:
                raise NotificationError("Passwort ist zu lang.")
            if value.strip():
                smtp_password = value

        # Effektive Secret-Lage nach Clear/Speichern
        has_token = bool(telegram_token) or (
            not telegram_clear
            and self._read_secret(self._telegram_token_path) is not None
        )
        has_password = bool(smtp_password) or (
            not smtp_clear
            and self._read_secret(self._smtp_password_path) is not None
        )

        if new["telegram_enabled"] and (
            not new["telegram_chat_id"] or not has_token
        ):
            raise NotificationError(
                "Telegram ist nicht vollständig eingerichtet (Bot-Token und Chat-ID nötig)."
            )

        if new["smtp_enabled"]:
            if (
                not new["smtp_host"]
                or not new["smtp_from"]
                or not new["smtp_to"]
                or not (1 <= int(new["smtp_port"]) <= 65535)
            ):
                raise NotificationError(
                    "E-Mail ist nicht vollständig eingerichtet (SMTP-Host, Absender und Empfänger nötig)."
                )
            if new["smtp_username"] and not has_password:
                raise NotificationError("Für den SMTP-Benutzer fehlt das Passwort.")

        # Persistieren: erst Secrets, dann nicht-geheime Einstellungen
        if telegram_clear:
            self._clear_secret(self._telegram_token_path)
        if telegram_token:
            self._write_secret(self._telegram_token_path, telegram_token)
        if smtp_clear:
            self._clear_secret(self._smtp_password_path)
        if smtp_password:
            self._write_secret(self._smtp_password_path, smtp_password)

        await self.db.set_setting(
            "notify_telegram_enabled", "1" if new["telegram_enabled"] else "0"
        )
        await self.db.set_setting("notify_telegram_chat_id", str(new["telegram_chat_id"]))
        await self.db.set_setting(
            "notify_smtp_enabled", "1" if new["smtp_enabled"] else "0"
        )
        await self.db.set_setting("notify_smtp_host", str(new["smtp_host"]))
        await self.db.set_setting("notify_smtp_port", str(int(new["smtp_port"])))
        await self.db.set_setting("notify_smtp_security", str(new["smtp_security"]))
        await self.db.set_setting("notify_smtp_username", str(new["smtp_username"]))
        await self.db.set_setting("notify_smtp_from", str(new["smtp_from"]))
        await self.db.set_setting("notify_smtp_to", str(new["smtp_to"]))
        return await self.get_settings()

    async def _telegram_config(self) -> dict[str, Any] | None:
        values = await self._load_values()
        token = self._read_secret(self._telegram_token_path)
        chat_id = values["telegram_chat_id"]
        if not token or not chat_id:
            return None
        return {"token": token, "chat_id": chat_id}

    async def _smtp_config(self) -> dict[str, Any] | None:
        values = await self._load_values()
        password = self._read_secret(self._smtp_password_path)
        host = values["smtp_host"]
        from_addr = values["smtp_from"]
        to_addr = values["smtp_to"]
        port = int(values["smtp_port"])
        if not host or not from_addr or not to_addr or not (1 <= port <= 65535):
            return None
        if values["smtp_username"] and not password:
            return None
        return {
            "host": host,
            "port": port,
            "security": values["smtp_security"],
            "username": values["smtp_username"],
            "password": password or "",
            "from_addr": from_addr,
            "to_addr": to_addr,
        }

    async def send_test(self, channel: str) -> dict[str, Any]:
        if channel not in ("telegram", "email"):
            raise NotificationError("Unbekannter Kanal.")
        if channel == "telegram":
            config = await self._telegram_config()
            if config is None:
                raise NotificationError("Telegram ist nicht vollständig eingerichtet.")
            sender = self._telegram_sender
        else:
            config = await self._smtp_config()
            if config is None:
                raise NotificationError("E-Mail ist nicht vollständig eingerichtet.")
            sender = self._email_sender
        try:
            result = sender(config, _TEST_TEXT)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - kein Secret loggen
            logger.warning(
                "Testnachricht an %s fehlgeschlagen: %s", channel, type(exc).__name__
            )
            raise NotificationError(
                "Testnachricht konnte nicht gesendet werden.", 502
            ) from exc
        return {"ok": True, "message": "Testnachricht gesendet."}

    # ------------------------------------------------------------- Meldungs-CRUD
    @staticmethod
    def _row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
        data = _json_loads(row.get("data_json"), {})
        if not isinstance(data, dict):
            data = {}
        delivery = _json_loads(row.get("delivery_json"), None)
        if not isinstance(delivery, dict):
            delivery = None
        return {
            "id": int(row["id"]),
            "created_at": row["created_at"],
            "kind": row["kind"],
            "severity": row["severity"],
            "title": row["title"],
            "message": row["message"],
            "data": data,
            "read": bool(row.get("read")),
            "delivery": delivery,
        }

    async def unread_count(self) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS c FROM notifications WHERE read = 0"
        )
        return int(row["c"]) if row is not None else 0

    async def list(
        self, limit: int = 50, offset: int = 0, unread_only: bool = False
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise NotificationError("limit muss zwischen 1 und 200 liegen.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise NotificationError("offset darf nicht negativ sein.")
        where = "WHERE read = 0" if unread_only else ""
        total_row = await self.db.fetchone(
            f"SELECT COUNT(*) AS c FROM notifications {where}"
        )
        rows = await self.db.fetchall(
            f"SELECT * FROM notifications {where} ORDER BY created_at DESC, id DESC "
            "LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return {
            "notifications": [self._row_to_dict(row) for row in rows],
            "unread": await self.unread_count(),
            "total": int(total_row["c"]) if total_row is not None else 0,
            "limit": limit,
            "offset": offset,
        }

    async def _require_row(self, notification_id: int) -> dict[str, Any]:
        row = await self.db.fetchone(
            "SELECT * FROM notifications WHERE id = ?", (notification_id,)
        )
        if row is None:
            raise NotificationError("Meldung nicht gefunden.", 404)
        return row

    async def mark_read(self, notification_id: int) -> dict[str, Any]:
        await self._require_row(notification_id)
        await self.db.execute(
            "UPDATE notifications SET read = 1 WHERE id = ?", (notification_id,)
        )
        row = await self._require_row(notification_id)
        return {
            "notification": self._row_to_dict(row),
            "unread": await self.unread_count(),
        }

    async def mark_all_read(self) -> dict[str, Any]:
        await self.db.execute("UPDATE notifications SET read = 1 WHERE read = 0")
        return {
            "ok": True,
            "message": "Alle Meldungen als gelesen markiert.",
            "unread": 0,
        }

    async def delete(self, notification_id: int) -> dict[str, Any]:
        await self._require_row(notification_id)
        await self.db.execute(
            "DELETE FROM notifications WHERE id = ?", (notification_id,)
        )
        return {
            "ok": True,
            "message": "Meldung gelöscht.",
            "unread": await self.unread_count(),
        }

    async def delete_all(self) -> dict[str, Any]:
        await self.db.execute("DELETE FROM notifications")
        return {"ok": True, "message": "Meldungen gelöscht.", "unread": 0}

    # ------------------------------------------------------------------ Zustellung
    async def _deliver(
        self, notification_id: int, title: str, message: str, demo: bool
    ) -> None:
        text = f"{title}\n{message}"
        if demo:
            text += "\n(Demo-Modus: simuliert)"
        delivery: dict[str, str] = {}

        try:
            if (await self.db.get_setting("notify_telegram_enabled")) == "1":
                config = await self._telegram_config()
                if config is None:
                    delivery["telegram"] = "not_configured"
                else:
                    try:
                        result = self._telegram_sender(config, text)
                        if inspect.isawaitable(result):
                            await result
                        delivery["telegram"] = "sent"
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - kein Token loggen
                        logger.warning(
                            "Telegram-Zustellung fehlgeschlagen: %s", type(exc).__name__
                        )
                        delivery["telegram"] = "failed"
            else:
                delivery["telegram"] = "disabled"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Telegram-Zustellung fehlgeschlagen: %s", type(exc).__name__
            )
            delivery["telegram"] = "failed"

        try:
            if (await self.db.get_setting("notify_smtp_enabled")) == "1":
                config = await self._smtp_config()
                if config is None:
                    delivery["email"] = "not_configured"
                else:
                    try:
                        result = self._email_sender(config, text)
                        if inspect.isawaitable(result):
                            await result
                        delivery["email"] = "sent"
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - kein Passwort loggen
                        logger.warning(
                            "E-Mail-Zustellung fehlgeschlagen: %s", type(exc).__name__
                        )
                        delivery["email"] = "failed"
            else:
                delivery["email"] = "disabled"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "E-Mail-Zustellung fehlgeschlagen: %s", type(exc).__name__
            )
            delivery["email"] = "failed"

        try:
            await self.db.execute(
                "UPDATE notifications SET delivery_json = ? WHERE id = ?",
                (json.dumps(delivery, ensure_ascii=False), notification_id),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Zustellstatus nicht speicherbar: %s", type(exc).__name__)

    async def wait_pending(self) -> None:
        while self._pending:
            pending = list(self._pending)
            await asyncio.gather(*pending, return_exceptions=True)

    async def _emit(
        self,
        kind: str,
        severity: str,
        title: str,
        message: str,
        *,
        data: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
    ) -> dict[str, Any] | None:
        if severity not in ("info", "warn", "error"):
            severity = "info"
        payload = dict(data or {})
        if dedupe_key is not None:
            existing = await self.db.fetchone(
                "SELECT id FROM notifications WHERE dedupe_key = ?", (dedupe_key,)
            )
            if existing is not None:
                return None
            tombstone = await self.db.fetchone(
                "SELECT dedupe_key FROM notification_dedupe WHERE dedupe_key = ?",
                (dedupe_key,),
            )
            if tombstone is not None:
                return None
        now = _now_iso()
        try:
            notification_id = await self.db.execute(
                "INSERT INTO notifications(created_at, kind, severity, title, message, "
                "data_json, read, dedupe_key, delivery_json) VALUES (?, ?, ?, ?, ?, ?, 0, ?, NULL)",
                (
                    now,
                    kind,
                    severity,
                    title,
                    message,
                    json.dumps(payload, ensure_ascii=False),
                    dedupe_key,
                ),
            )
            if dedupe_key is not None:
                await self.db.execute(
                    "INSERT OR IGNORE INTO notification_dedupe(dedupe_key, created_at) "
                    "VALUES (?, ?)",
                    (dedupe_key, now),
                )
        except sqlite3.IntegrityError:
            return None
        row = await self.db.fetchone(
            "SELECT * FROM notifications WHERE id = ?", (notification_id,)
        )
        if row is None:
            return None
        notification = self._row_to_dict(row)

        controller = self.controller
        bus = getattr(controller, "bus", None) if controller is not None else None
        if bus is not None and hasattr(bus, "broadcast"):
            try:
                unread = await self.unread_count()
                await bus.broadcast(
                    {
                        "type": "notification",
                        "data": {"notification": notification, "unread": unread},
                    }
                )
            except Exception as exc:  # noqa: BLE001 - Broadcast darf nicht stören
                logger.debug("Meldungs-Broadcast fehlgeschlagen: %s", type(exc).__name__)

        task = asyncio.create_task(
            self._deliver(
                int(notification["id"]), title, message, bool(payload.get("demo"))
            )
        )
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return notification

    # ---------------------------------------------------------------- Erkennung
    @staticmethod
    def _online_value(state: Any) -> bool | None:
        online = getattr(state, "online", None)
        if isinstance(online, bool):
            return online
        if getattr(state, "status", None) == "offline":
            return False
        return None

    @staticmethod
    def _error_sig(state: Any) -> tuple[int | None, str | None] | None:
        error = getattr(state, "error", None)
        if error is None:
            return None
        active = getattr(error, "active", True)
        if active is False:
            return None
        code = getattr(error, "code", None)
        message = getattr(error, "message", None)
        if code is not None:
            try:
                code = int(code)
            except (TypeError, ValueError):
                code = None
        return (code, message)

    @staticmethod
    def _cloud_value(state: Any) -> str | None:
        connection = getattr(state, "connection", None)
        cloud = getattr(connection, "cloud", None) if connection is not None else None
        if cloud == "connected":
            return "connected"
        if cloud == "disconnected":
            return "disconnected"
        return None

    def _reset_transition_baseline(self) -> None:
        self._state_baseline = False
        self._last_source = None
        self._last_status = None
        self._last_online = None
        self._last_error_sig = None
        self._last_cloud = None

    def reset_baselines(self) -> None:
        """Nach einem Restore: Übergänge und Filament-Bestand neu einlesen."""
        self._reset_transition_baseline()
        self._low_spools = None

    async def _check_transitions(self, state: Any, is_demo: bool) -> None:
        source = getattr(state, "source", "none")
        if source not in ("demo", "live"):
            self._reset_transition_baseline()
            return
        status = getattr(state, "status", "unknown")
        online = self._online_value(state)
        error_sig = self._error_sig(state)
        cloud = None if is_demo else self._cloud_value(state)

        if source != self._last_source or not self._state_baseline:
            self._reset_transition_baseline()
            self._last_source = source
            self._last_status = status
            self._last_online = online
            self._last_error_sig = error_sig
            self._last_cloud = cloud
            self._state_baseline = True
            return

        data: dict[str, Any] = {"demo": True} if is_demo else {}
        job = getattr(state, "job", None)
        filename = getattr(job, "filename", None) if job is not None else None
        if filename and source:
            data = {**data, "filename": filename}

        # 1) Druckstatus
        if status != self._last_status:
            label = f"‚{filename}‘" if filename else None
            if status == "printing" and self._last_status not in ("printing", "paused"):
                text = (
                    f"Der Druck {label} wurde gestartet."
                    if label
                    else "Ein Druck wurde gestartet."
                )
                await self._emit("print_started", "info", "Druck gestartet", text, data=data)
            elif status == "paused" and self._last_status == "printing":
                text = (
                    f"Der Druck {label} wurde pausiert."
                    if label
                    else "Der Druck wurde pausiert."
                )
                await self._emit("print_paused", "warn", "Druck pausiert", text, data=data)
            elif status == "finished":
                text = (
                    f"Der Druck {label} ist abgeschlossen."
                    if label
                    else "Der Druck ist abgeschlossen."
                )
                await self._emit(
                    "print_finished", "info", "Druck abgeschlossen", text, data=data
                )
            elif status == "error":
                text = (
                    f"Druck {label} fehlgeschlagen."
                    if label
                    else "Der Druck ist fehlgeschlagen."
                )
                error = getattr(state, "error", None)
                error_message = getattr(error, "message", None) if error is not None else None
                if error_message:
                    text = text.rstrip(".") + f": {error_message}"
                    if not text.endswith((".", "!", "?")):
                        text += "."
                await self._emit(
                    "print_failed", "error", "Druck fehlgeschlagen", text, data=data
                )

        # 2) Online/Offline
        if online is not None:
            if self._last_online is not None and online != self._last_online:
                if online:
                    await self._emit(
                        "printer_online",
                        "info",
                        "Drucker wieder online",
                        "Der Drucker ist wieder erreichbar.",
                        data=data,
                    )
                else:
                    await self._emit(
                        "printer_offline",
                        "warn",
                        "Drucker offline",
                        "Der Drucker ist nicht mehr erreichbar.",
                        data=data,
                    )
            self._last_online = online

        # 3) Fehlercode / ACE-Fehler
        if error_sig != self._last_error_sig:
            if error_sig is not None:
                code, message = error_sig
                if code is not None and message:
                    text = f"Fehlercode {code}: {message}"
                elif code is not None:
                    text = f"Fehlercode {code}."
                elif message:
                    text = message
                else:
                    text = "Der Drucker meldet einen Fehler."
                err_data: dict[str, Any] = {"code": code, "message": message}
                if is_demo:
                    err_data["demo"] = True
                await self._emit(
                    "error_code", "error", "Fehlercode erkannt", text, data=err_data
                )
                if code is not None and code in ACE_ERROR_CODES:
                    ace_data: dict[str, Any] = {"code": code}
                    if is_demo:
                        ace_data["demo"] = True
                    await self._emit(
                        "ace_error",
                        "error",
                        "ACE meldet einen Fehler",
                        f"Der ACE meldet einen Fehler (Code {code}). "
                        "Bitte ACE prüfen und ggf. neu starten.",
                        data=ace_data,
                    )
            self._last_error_sig = error_sig

        # 4) Cloud-Verbindung (nur live)
        if not is_demo and cloud is not None:
            if self._last_cloud is not None and cloud != self._last_cloud:
                if cloud == "disconnected" and self._last_cloud == "connected":
                    await self._emit(
                        "cloud_lost",
                        "warn",
                        "Cloud-Verbindung verloren",
                        "Die Verbindung zur Anycubic Cloud ist getrennt.",
                    )
                elif cloud == "connected" and self._last_cloud == "disconnected":
                    await self._emit(
                        "cloud_restored",
                        "info",
                        "Cloud-Verbindung wiederhergestellt",
                        "Die Verbindung zur Anycubic Cloud ist wiederhergestellt.",
                    )
            self._last_cloud = cloud

        self._last_status = status

    async def _token_status(self) -> Any:
        controller = self.controller
        if controller is None:
            return None
        store = getattr(controller, "token_store", None)
        if store is not None and hasattr(store, "status"):
            try:
                status = store.status()
                if inspect.isawaitable(status):
                    status = await status
                if status is not None:
                    return status
            except Exception:  # noqa: BLE001
                pass
        get_setup = getattr(controller, "get_setup", None)
        if callable(get_setup):
            try:
                setup = get_setup()
                if inspect.isawaitable(setup):
                    setup = await setup
                if isinstance(setup, dict):
                    return setup.get("token")
                return getattr(setup, "token", None)
            except Exception:  # noqa: BLE001
                return None
        return None

    @staticmethod
    def _token_fields(status: Any) -> tuple[str | None, str | None]:
        if status is None:
            return (None, None)
        if isinstance(status, dict):
            return (status.get("state"), status.get("expires_at"))
        return (getattr(status, "state", None), getattr(status, "expires_at", None))

    async def _reconcile_dedupe(self, prefix: str, active_keys: set[str]) -> None:
        """Vergisst Dedupe-Marken, deren Bedingung nicht mehr besteht."""
        rows = await self.db.fetchall(
            "SELECT dedupe_key FROM notification_dedupe WHERE dedupe_key LIKE ?",
            (prefix + "%",),
        )
        for row in rows:
            key = row.get("dedupe_key")
            if not key or key in active_keys:
                continue
            try:
                await self.db.execute(
                    "DELETE FROM notification_dedupe WHERE dedupe_key = ?", (key,)
                )
                await self.db.execute(
                    "UPDATE notifications SET dedupe_key = NULL WHERE dedupe_key = ?",
                    (key,),
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "Dedupe-Bereinigung übersprungen: %s", type(exc).__name__
                )

    async def _check_due(self, is_demo: bool) -> None:
        # 1) Token abgelaufen (nur live)
        if not is_demo:
            token_status_obj = await self._token_status()
            token_state, expires_at = self._token_fields(token_status_obj)
            token_active: set[str] = set()
            if token_state == "expired":
                token_key = f"token_expired:{expires_at or 'unknown'}"
                token_active.add(token_key)
                await self._emit(
                    "token_expired",
                    "warn",
                    "Token abgelaufen",
                    "Der Anycubic Slicer-Token ist abgelaufen. "
                    "Bitte in den Einstellungen erneuern.",
                    data={},
                    dedupe_key=token_key,
                )
            # Nur bereinigen, wenn der Token-Status wirklich lesbar war
            # (ein kurzer Lesefehler darf keinen doppelten Alarm auslösen).
            if token_status_obj is not None and self.controller is not None:
                await self._reconcile_dedupe("token_expired:", token_active)

        # 2) Warteschlange wartet auf Druckplattenreinigung
        waiting_active: set[str] = set()
        rows = await self.db.fetchall(
            "SELECT * FROM queue_items WHERE status = 'waiting_plate' ORDER BY id"
        )
        for row in rows:
            item_id = int(row["id"])
            filename = row.get("filename") or "?"
            waiting_key = f"queue_waiting_plate:{item_id}:{row.get('ended_at')}"
            waiting_active.add(waiting_key)
            await self._emit(
                "queue_waiting_plate",
                "warn",
                "Warteschlange wartet auf Druckplattenreinigung",
                f"Der Druck ‚{filename}‘ ist fertig. Bitte Druckplatte reinigen "
                "und in der Warteschlange freigeben.",
                data=(
                    {"demo": True, "queue_item_id": item_id, "filename": row.get("filename")}
                    if is_demo
                    else {"queue_item_id": item_id, "filename": row.get("filename")}
                ),
                dedupe_key=waiting_key,
            )
        await self._reconcile_dedupe("queue_waiting_plate:", waiting_active)

        # 3) Filament reicht nicht (Warteschlange)
        shortage_active: set[str] = set()
        rows = await self.db.fetchall(
            "SELECT * FROM queue_items WHERE status = 'queued' ORDER BY id"
        )
        for row in rows:
            check = _json_loads(row.get("check_json"), None)
            if not isinstance(check, dict) or check.get("ok") is not False:
                continue
            raw_warnings = check.get("warnings") or []
            warnings = [str(w) for w in raw_warnings if w] if isinstance(raw_warnings, list) else []
            failed_reasons: list[str] = []
            items = check.get("items") or []
            if isinstance(items, list):
                for item in items:
                    if (
                        isinstance(item, dict)
                        and item.get("ok") is False
                        and item.get("reason")
                    ):
                        failed_reasons.append(str(item["reason"]))
            if warnings:
                reason = warnings[0]
            elif failed_reasons:
                reason = failed_reasons[0]
            else:
                reason = "Filament reicht nicht."
            signature = json.dumps(
                {"warnings": warnings, "reasons": failed_reasons},
                ensure_ascii=False,
                sort_keys=True,
            )
            digest = hashlib.sha1(signature.encode("utf-8")).hexdigest()[:12]
            item_id = int(row["id"])
            filename = row.get("filename") or "?"
            shortage_key = f"filament_shortage:{item_id}:{digest}"
            shortage_active.add(shortage_key)
            await self._emit(
                "filament_shortage",
                "warn",
                "Filament reicht nicht",
                f"Auftrag ‚{filename}‘: {reason}",
                data=(
                    {"demo": True, "queue_item_id": item_id, "filename": row.get("filename")}
                    if is_demo
                    else {"queue_item_id": item_id, "filename": row.get("filename")}
                ),
                dedupe_key=shortage_key,
            )
        await self._reconcile_dedupe("filament_shortage:", shortage_active)

        # 4) Filamentbestand niedrig (Übergang, erster Poll = Baseline)
        rows = await self.db.fetchall(
            "SELECT * FROM spools WHERE status = 'active' ORDER BY id"
        )
        current: dict[int, dict[str, Any]] = {}
        for row in rows:
            if _is_low_spool(row):
                current[int(row["id"])] = row
        if self._low_spools is None:
            self._low_spools = set(current)
        else:
            for spool_id in sorted(set(current) - self._low_spools):
                row = current[spool_id]
                code = row.get("code")
                name = f"Spule {code}" if code else f"Spule {spool_id}"
                parts = [
                    str(part)
                    for part in (row.get("material"), row.get("color_name"))
                    if part
                ]
                if parts:
                    name += f" ({', '.join(parts)})"
                remaining = _num(row.get("remaining_g"))
                rest = f"{remaining:g} g" if remaining is not None else "unbekannt"
                await self._emit(
                    "filament_low",
                    "warn",
                    "Filamentbestand niedrig",
                    f"{name} hat nur noch {rest}.",
                    data=(
                        {"demo": True, "spool_id": spool_id, "code": code}
                        if is_demo
                        else {"spool_id": spool_id, "code": code}
                    ),
                )
            self._low_spools = set(current)

        # 5) Wartung fällig
        if self.maintenance is not None:
            maintenance_ok = True
            try:
                tasks = await self.maintenance.due_tasks()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Wartungsprüfung übersprungen: %s", type(exc).__name__)
                tasks = []
                maintenance_ok = False
            maintenance_active: set[str] = set()
            for task in tasks or []:
                if not isinstance(task, dict):
                    continue
                task_id = task.get("id")
                name = task.get("name") or "?"
                reasons = task.get("due_reasons") or []
                reasons_text = (
                    ", ".join(str(reason) for reason in reasons)
                    if reasons
                    else "Intervall erreicht"
                )
                maintenance_key = (
                    f"maintenance_due:{task_id}:{task.get('last_done_at') or 'never'}:"
                    f"{task.get('interval_hours')}:{task.get('interval_days')}"
                )
                maintenance_active.add(maintenance_key)
                await self._emit(
                    "maintenance_due",
                    "warn",
                    "Wartung fällig",
                    f"Wartung ‚{name}‘ ist fällig: {reasons_text}.",
                    data=(
                        {"demo": True, "task_id": task_id, "name": name}
                        if is_demo
                        else {"task_id": task_id, "name": name}
                    ),
                    dedupe_key=maintenance_key,
                )
            if maintenance_ok:
                await self._reconcile_dedupe(
                    "maintenance_due:", maintenance_active
                )

    async def poll_once(self, state: Any = None) -> None:
        if state is None:
            controller = self.controller
            if controller is not None:
                try:
                    state = await controller.get_state()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Zustand nicht abrufbar: %s", type(exc).__name__)
                    state = None
        if state is None:
            # Ohne Zustand laufen nur die DB-basierten Dauerprüfungen.
            self._reset_transition_baseline()
            await self._check_due(False)
            return
        is_demo = getattr(state, "source", "none") == "demo"
        await self._check_transitions(state, is_demo)
        await self._check_due(is_demo)
