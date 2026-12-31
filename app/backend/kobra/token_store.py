"""Lokaler Token-Speicher für den Anycubic-Slicer-Token.

Der Token liegt in einer eigenen Datei unter data/secrets/ (Rechte 0600),
nie in der Datenbank, nie in Logs und nie in einer API-Antwort.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from .schemas import TokenStatus

EXPIRING_DAYS = 14
TOKEN_FILENAME = "anycubic_token.txt"


class TokenFormatError(ValueError):
    """Ungültiges Token-Format. Die Meldung ist auf Deutsch und nie der Tokenwert."""


def clean_token_text(raw: str) -> str:
    """Entfernt umgebende Leerzeichen und Anführungszeichen."""
    text = (raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    return text


def decode_jwt_payload(token: str) -> dict:
    """Liest den Payload-Teil eines JWT ohne Signaturprüfung.

    Wirft TokenFormatError, wenn der Aufbau kein JWT ist.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenFormatError(
            "Das Token-Format ist ungültig. Ein Slicer-Token besteht aus drei "
            "durch Punkte getrennten Teilen (JWT) und beginnt mit \"eyJ\"."
        )
    header_b64, payload_b64, signature_b64 = parts
    if not header_b64.startswith("eyJ"):
        raise TokenFormatError(
            "Das Token-Format ist ungültig. Ein Slicer-Token beginnt mit \"eyJ\"."
        )
    if not payload_b64 or not signature_b64:
        raise TokenFormatError("Das Token-Format ist unvollständig.")
    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise TokenFormatError(
            "Der Inhalt des Tokens ist nicht lesbar. Bitte den Slicer-Token "
            "vollständig kopieren."
        ) from exc
    if not isinstance(payload, dict):
        raise TokenFormatError("Der Inhalt des Tokens ist kein gültiges JWT.")
    return payload


def validate_token(token: str) -> str:
    """Prüft das Format und gibt den bereinigten Token zurück."""
    cleaned = clean_token_text(token)
    if not cleaned:
        raise TokenFormatError("Bitte einen Token eingeben.")
    if len(cleaned) < 20:
        raise TokenFormatError(
            "Das Token-Format ist ungültig. Der Slicer-Token ist ein langer Text."
        )
    decode_jwt_payload(cleaned)
    return cleaned


def _iso_utc(ts: float) -> str:
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


class TokenStore:
    """Speichert den Token in data/secrets/anycubic_token.txt."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = Path(data_dir)
        self._secrets_dir = self._data_dir / "secrets"
        self._path = self._secrets_dir / TOKEN_FILENAME

    @property
    def path(self) -> Path:
        return self._path

    def _ensure_dir(self) -> None:
        self._secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._secrets_dir, 0o700)
        except OSError:
            pass

    def save(self, token: str) -> str:
        """Prüft und speichert den Token. Gibt den bereinigten Token zurück."""
        cleaned = validate_token(token)
        self._ensure_dir()
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(cleaned + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self._path)
        try:
            os.chmod(self._path, 0o600)
        except OSError:
            pass
        return cleaned

    def read_raw(self) -> str | None:
        """Liest den Token. Nur intern verwenden, nie zurückgeben oder loggen."""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except OSError:
            return None
        cleaned = clean_token_text(raw)
        return cleaned or None

    def clear(self) -> None:
        try:
            self._path.unlink()
        except FileNotFoundError:
            pass

    def status(self, now: datetime | None = None) -> TokenStatus:
        """Frischer Status aus der Datei. Enthält niemals den Tokenwert."""
        if not self._path.exists():
            return TokenStatus(present=False, state="missing")

        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        raw = self.read_raw()
        if raw is None:
            return TokenStatus(
                present=True,
                state="invalid",
                warning="Die Token-Datei ist leer. Bitte einen neuen Slicer-Token eingeben.",
            )
        try:
            payload = decode_jwt_payload(raw)
        except TokenFormatError:
            return TokenStatus(
                present=True,
                state="invalid",
                warning="Der gespeicherte Token hat ein ungültiges Format. Bitte neu eingeben.",
            )

        exp = payload.get("exp")
        if not isinstance(exp, (int, float)) or isinstance(exp, bool):
            return TokenStatus(
                present=True,
                state="unknown",
                warning="Das Ablaufdatum des Tokens ist nicht lesbar. Gültigkeit prüft die Cloud.",
            )

        expires_at = _iso_utc(float(exp))
        days_left = math.floor((float(exp) - now.timestamp()) / 86400)

        if float(exp) <= now.timestamp():
            return TokenStatus(
                present=True,
                state="expired",
                expires_at=expires_at,
                days_left=days_left,
                warning="Der Token ist abgelaufen. Bitte einen neuen Slicer-Token eingeben.",
            )
        if days_left <= EXPIRING_DAYS:
            when = (
                "in weniger als einem Tag"
                if days_left <= 0
                else f"in {days_left} Tagen"
            )
            return TokenStatus(
                present=True,
                state="expiring",
                expires_at=expires_at,
                days_left=days_left,
                warning=f"Der Token läuft {when} ab. Bitte rechtzeitig erneuern.",
            )
        return TokenStatus(
            present=True,
            state="valid",
            expires_at=expires_at,
            days_left=days_left,
        )
