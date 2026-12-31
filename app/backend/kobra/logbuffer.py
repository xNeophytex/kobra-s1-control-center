"""Ringpuffer für Log-Meldungen der Diagnose-Ansicht (Welle 5).

Der Puffer hält nur die letzten Meldungen seit Serverstart und maskiert
Tokens, Passwörter und ähnliche Geheimnisse, bevor sie gespeichert werden.
"""

from __future__ import annotations

import logging
import re
import threading
import traceback
from collections import deque
from datetime import datetime, timezone
from typing import Any

DEFAULT_CAPACITY = 400
_MAX_MESSAGE_CHARS = 2000

_LEVELS: dict[str, set[int]] = {
    "warning": {logging.WARNING, logging.ERROR, logging.CRITICAL},
    "error": {logging.ERROR, logging.CRITICAL},
    "info": {logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL},
    "all": {
        logging.DEBUG,
        logging.INFO,
        logging.WARNING,
        logging.ERROR,
        logging.CRITICAL,
    },
}

# JWT-artige Zeichenketten (drei Teile, Kopfteil beginnt mit eyJ)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
# Authorization-Header: "Bearer <wert>"
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
# Telegram-Bot-Token: <Ziffern>:<Zeichen>
_TELEGRAM_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
# key=value, key: value und JSON-/Quoted-Formen ("token": "...") für
# typische Geheimnisnamen wie token, password, smtp_password, api_key.
_KEY_VALUE_RE = re.compile(
    r"(?i)"
    r"(?P<prefix>[\"']?\b(?:[A-Za-z0-9_.-]*(?:token|password|passwort|secret)|authorization|api[_-]?key)\b[\"']?\s*[=:]\s*)"
    r"(?P<value>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s&,;]+)"
)


def _mask_key_value(match: re.Match[str]) -> str:
    value = match.group("value")
    quote = value[0] if value[:1] in ("'", '"') else ""
    return f"{match.group('prefix')}{quote}***{quote}"


def sanitize_log_text(text: str) -> str:
    """Maskiert bekannte Geheimnis-Muster in einer Log-Meldung."""
    value = str(text)
    value = _JWT_RE.sub("***", value)
    value = _BEARER_RE.sub(lambda m: f"{m.group(1)} ***", value)
    value = _TELEGRAM_TOKEN_RE.sub("***", value)
    value = _KEY_VALUE_RE.sub(_mask_key_value, value)
    if len(value) > _MAX_MESSAGE_CHARS:
        value = value[:_MAX_MESSAGE_CHARS - 1] + "…"
    return value


def _utc_iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


class RingBufferHandler(logging.Handler):
    """Speichert formatierte Log-Meldungen (bereinigt) in einem Ringpuffer."""

    _kobra_log_buffer = True

    def __init__(self, capacity: int = DEFAULT_CAPACITY, level: int = logging.INFO) -> None:
        super().__init__(level=level)
        self.capacity = max(1, int(capacity))
        self._entries: deque[dict[str, Any]] = deque(maxlen=self.capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info:
                message = message + "\n" + "".join(
                    traceback.format_exception(*record.exc_info)
                )
            entry = {
                "time": _utc_iso(record.created),
                "level": record.levelname,
                "logger": record.name,
                "message": sanitize_log_text(message),
            }
            with self._lock:
                self._entries.append(entry)
        except Exception:  # Logging darf niemals die Anwendung stören
            self.handleError(record)

    def snapshot(self) -> list[dict[str, Any]]:
        """Kopie aller Einträge, älteste zuerst."""
        with self._lock:
            return [dict(item) for item in self._entries]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


def _find_handler() -> RingBufferHandler | None:
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, RingBufferHandler):
            return handler
    return None


def install_log_buffer(level: int = logging.INFO, capacity: int = DEFAULT_CAPACITY) -> RingBufferHandler:
    """Hängt den Ringpuffer idempotent an den Root-Logger."""
    existing = _find_handler()
    if existing is not None:
        existing.setLevel(level)
        return existing
    handler = RingBufferHandler(capacity=capacity, level=level)
    logging.getLogger().addHandler(handler)
    return handler


def get_log_buffer() -> RingBufferHandler | None:
    return _find_handler()


def get_entries(limit: int = 100, level: str = "warning") -> list[dict[str, Any]]:
    """Liefert die neuesten passenden Einträge (neueste zuerst)."""
    key = str(level or "").strip().lower()
    allowed_levels = _LEVELS.get(key)
    if allowed_levels is None:
        raise ValueError("Ungültige Log-Stufe.")
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = 100
    if count < 1:
        count = 1
    if count > 1000:
        count = 1000
    handler = _find_handler()
    if handler is None:
        return []
    selected = [
        entry for entry in handler.snapshot() if logging.getLevelName(entry["level"]) in allowed_levels
    ]
    selected.reverse()
    return selected[:count]


def buffer_size() -> int:
    handler = _find_handler()
    return len(handler) if handler is not None else 0
