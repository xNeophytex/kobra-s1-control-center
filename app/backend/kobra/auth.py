"""Optionaler Zugriffsschutz und Schutz gegen fremde Webseiten.

Standardmäßig ist der Schutz aus. Aktiviert liegt nur ein Prüfwert des
Passworts oder Zugangstokens unter ``data/secrets/auth.json`` (Rechte 0600).
Der Sitzungsschlüssel liegt daneben in ``data/secrets/session.key``. Beide
Dateien sind nie in Backups, Exporten, Logs oder API-Antworten enthalten.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

AUTH_FILENAME = "auth.json"
SESSION_KEY_FILENAME = "session.key"
COOKIE_NAME = "kobra_session"
CSRF_HEADER = "X-Kobra-Request"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

SESSION_MAX_AGE = 30 * 86400
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 200
MAX_SECRET_LENGTH = 512
PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16
TOKEN_BYTES = 32


class AuthError(Exception):
    """Fehler des Zugriffsschutzes mit deutscher Meldung und HTTP-Status."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LoginThrottle:
    """Bremse gegen viele Anmeldeversuche je Client, im Speicher."""

    def __init__(
        self,
        max_attempts: int = 5,
        lock_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.lock_seconds = max(1, int(lock_seconds))
        self._clock = clock or time.monotonic
        # key -> (Fehlversuche, gesperrt bis)
        self._state: dict[str, tuple[int, float]] = {}

    def retry_after(self, key: str) -> int:
        now = self._clock()
        failures, locked_until = self._state.get(key, (0, 0.0))
        if locked_until > now:
            return max(1, int(math.ceil(locked_until - now)))
        return 0

    def add_failure(self, key: str) -> int:
        now = self._clock()
        failures, locked_until = self._state.get(key, (0, 0.0))
        if locked_until and locked_until <= now:
            failures, locked_until = 0, 0.0
        failures += 1
        if failures >= self.max_attempts:
            locked_until = now + self.lock_seconds
            failures = 0
        self._state[key] = (failures, locked_until)
        if locked_until > now:
            return max(1, int(math.ceil(locked_until - now)))
        return 0

    def reset(self, key: str) -> None:
        self._state.pop(key, None)


def _normalize_host(host: str | None, scheme: str) -> tuple[str, int] | None:
    if not host:
        return None
    text = host.strip().lower()
    if not text or "/" in text or "@" in text:
        return None
    try:
        parsed = urlsplit("//" + text)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not hostname or parsed.username is not None or parsed.password is not None:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return hostname.lower(), port


def origin_matches_host(origin: str | None, host: str | None) -> bool:
    """True, wenn der Origin-Header zur Host-Adresse der Anfrage passt."""
    if not origin or not host:
        return False
    try:
        parsed = urlsplit(origin.strip())
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        origin_port = parsed.port or (443 if scheme == "https" else 80)
        origin_host = parsed.hostname.lower()
    except ValueError:
        return False
    host_parts = _normalize_host(host, scheme)
    if host_parts is None:
        return False
    return host_parts == (origin_host, origin_port)


class AuthManager:
    """Verwaltet Passwort-/Token-Prüfwert, Sitzungsschlüssel und Cookies."""

    def __init__(
        self,
        data_dir: Path,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.secrets_dir = self.data_dir / "secrets"
        self.auth_path = self.secrets_dir / AUTH_FILENAME
        self.key_path = self.secrets_dir / SESSION_KEY_FILENAME
        self.iterations = PBKDF2_ITERATIONS
        self.session_max_age = SESSION_MAX_AGE
        self.throttle = LoginThrottle()
        self._clock = clock or time.time
        self._record: dict[str, Any] | None = None
        self._corrupt = False
        self._session_key: bytes | None = None
        self._load()

    # ----------------------------------------------------------- Dateien lesen
    @staticmethod
    def _validate_record(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError("kein Objekt")
        mode = raw.get("mode")
        if mode == "password":
            salt = raw.get("salt")
            digest = raw.get("hash")
            iterations = raw.get("iterations")
            if not isinstance(salt, str) or not salt:
                raise ValueError("Salz fehlt")
            if not isinstance(digest, str) or not digest:
                raise ValueError("Prüfwert fehlt")
            if not isinstance(iterations, int) or isinstance(iterations, bool):
                raise ValueError("Iterationen fehlen")
            if iterations < 1 or iterations > 10_000_000:
                raise ValueError("Iterationen ungültig")
            bytes.fromhex(salt)
            bytes.fromhex(digest)
            return {
                "version": 1,
                "mode": "password",
                "salt": salt,
                "iterations": iterations,
                "hash": digest,
                "created_at": raw.get("created_at"),
            }
        if mode == "token":
            digest = raw.get("hash")
            if not isinstance(digest, str) or len(digest) != 64:
                raise ValueError("Prüfwert fehlt")
            bytes.fromhex(digest)
            return {
                "version": 1,
                "mode": "token",
                "hash": digest,
                "created_at": raw.get("created_at"),
            }
        raise ValueError("unbekannter Modus")

    def _load(self) -> None:
        self._record = None
        self._corrupt = False
        self._session_key = None
        if self.auth_path.exists():
            try:
                raw = json.loads(self.auth_path.read_text(encoding="utf-8"))
                self._record = self._validate_record(raw)
            except (OSError, ValueError, TypeError):
                self._corrupt = True
        if self.key_path.exists():
            try:
                key_hex = self.key_path.read_text(encoding="utf-8").strip()
                key = bytes.fromhex(key_hex)
                if len(key) >= 16:
                    self._session_key = key
            except (OSError, ValueError):
                self._session_key = None

    def reload(self) -> None:
        self._load()

    # ----------------------------------------------------------- Dateien schreiben
    def _ensure_dir(self) -> None:
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.secrets_dir, 0o700)
        except OSError:
            pass

    def _atomic_write(self, path: Path, text: str) -> None:
        self._ensure_dir()
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _write_record(self, record: dict[str, Any]) -> None:
        self._atomic_write(
            self.auth_path,
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        )
        self._record = record
        self._corrupt = False

    # ----------------------------------------------------------- Status
    @property
    def enabled(self) -> bool:
        return self._corrupt or self._record is not None

    @property
    def corrupt(self) -> bool:
        return self._corrupt

    @property
    def mode(self) -> str | None:
        if self._corrupt or self._record is None:
            return None
        return str(self._record.get("mode"))

    def status(self, cookie: str | None, now: float | None = None) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "authenticated": self.authenticated(cookie, now),
            "mode": self.mode,
            "corrupt": self._corrupt,
        }

    # ----------------------------------------------------------- Einrichtung
    def set_password(self, password: str) -> None:
        if not isinstance(password, str):
            raise AuthError("Passwort fehlt.")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise AuthError(
                f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein."
            )
        if len(password) > MAX_PASSWORD_LENGTH:
            raise AuthError(
                f"Das Passwort ist zu lang (maximal {MAX_PASSWORD_LENGTH} Zeichen)."
            )
        salt = secrets.token_bytes(SALT_BYTES)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(self.iterations)
        )
        record = {
            "version": 1,
            "mode": "password",
            "salt": salt.hex(),
            "iterations": int(self.iterations),
            "hash": digest.hex(),
            "created_at": _now_iso(),
        }
        self._write_record(record)
        self.rotate_session_key()

    def set_token(self) -> str:
        token = secrets.token_urlsafe(TOKEN_BYTES)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        record = {
            "version": 1,
            "mode": "token",
            "hash": digest,
            "created_at": _now_iso(),
        }
        self._write_record(record)
        self.rotate_session_key()
        return token

    def clear(self) -> None:
        for path in (self.auth_path, self.key_path):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
        self._record = None
        self._corrupt = False
        self._session_key = None
        # Temp-Dateien nicht liegen lassen
        for path in (self.auth_path, self.key_path):
            try:
                path.with_name(path.name + ".tmp").unlink()
            except OSError:
                pass

    def verify_secret(self, secret: str) -> bool:
        if not isinstance(secret, str) or not secret or len(secret) > MAX_SECRET_LENGTH:
            return False
        if self._corrupt or self._record is None:
            return False
        record = self._record
        try:
            if record.get("mode") == "password":
                salt = bytes.fromhex(str(record["salt"]))
                expected = bytes.fromhex(str(record["hash"]))
                iterations = int(record["iterations"])
                actual = hashlib.pbkdf2_hmac(
                    "sha256", secret.encode("utf-8"), salt, iterations
                )
                return hmac.compare_digest(actual, expected)
            if record.get("mode") == "token":
                actual = hashlib.sha256(secret.encode("utf-8")).digest()
                expected = bytes.fromhex(str(record["hash"]))
                return hmac.compare_digest(actual, expected)
        except (KeyError, ValueError, TypeError):
            return False
        return False

    # ----------------------------------------------------------- Sitzungen
    def rotate_session_key(self) -> None:
        key = secrets.token_bytes(32)
        self._atomic_write(self.key_path, key.hex() + "\n")
        self._session_key = key

    def _ensure_session_key(self) -> bytes:
        if self._session_key is None:
            self.rotate_session_key()
        assert self._session_key is not None
        return self._session_key

    def make_session(self, now: float | None = None) -> tuple[str, int]:
        if not self.enabled or self._corrupt:
            raise AuthError("Der Zugriffsschutz ist nicht aktiv.", 400)
        key = self._ensure_session_key()
        current = self._clock() if now is None else now
        exp = int(current + int(self.session_max_age))
        nonce = secrets.token_urlsafe(12)
        payload = f"{exp}.{nonce}"
        signature = hmac.new(
            key, payload.encode("ascii"), hashlib.sha256
        ).hexdigest()
        return f"{payload}.{signature}", exp

    def _verified_expiry(self, cookie: str | None) -> int | None:
        if self._corrupt or self._record is None or not isinstance(cookie, str):
            return None
        if not cookie or len(cookie) > 256:
            return None
        parts = cookie.split(".")
        if len(parts) != 3:
            return None
        exp_text, nonce, signature = parts
        try:
            exp = int(exp_text)
        except ValueError:
            return None
        key = self._session_key
        if key is None:
            return None
        payload = f"{exp_text}.{nonce}"
        try:
            expected = hmac.new(
                key, payload.encode("ascii"), hashlib.sha256
            ).hexdigest()
        except UnicodeEncodeError:
            return None
        if not hmac.compare_digest(signature, expected):
            return None
        return exp

    def verify_session(self, cookie: str | None, now: float | None = None) -> bool:
        exp = self._verified_expiry(cookie)
        if exp is None:
            return False
        current = self._clock() if now is None else now
        return exp > int(current)

    def session_remaining(
        self, cookie: str | None, now: float | None = None
    ) -> float | None:
        """Restlaufzeit einer gültigen Sitzung in Sekunden, sonst None."""
        exp = self._verified_expiry(cookie)
        if exp is None:
            return None
        current = self._clock() if now is None else now
        if exp <= int(current):
            return None
        return float(exp) - float(current)

    def authenticated(self, cookie: str | None, now: float | None = None) -> bool:
        if not self.enabled:
            return True
        if self._corrupt:
            return False
        return self.verify_session(cookie, now)
