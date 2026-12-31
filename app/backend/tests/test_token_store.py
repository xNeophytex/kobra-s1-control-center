"""Tests für den Token-Speicher. Kein echter Token, nur Test-JWTs."""

from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import make_jwt
from kobra.token_store import TokenFormatError, TokenStore, validate_token


def test_missing_token(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    status = store.status()
    assert status.present is False
    assert status.state == "missing"
    assert status.warning is None
    assert store.read_raw() is None


@pytest.mark.parametrize("bad", ["", "   ", "abc", "eyJhbGciOiJIUzI1NiJ9.two", "nicht.kein.jwt"])
def test_validate_rejects_bad_format(tmp_path: Path, bad: str):
    store = TokenStore(tmp_path / "data")
    with pytest.raises(TokenFormatError) as excinfo:
        store.save(bad)
    message = str(excinfo.value)
    assert message
    assert bad not in message or bad == ""  # der Wert wird nie wiederholt
    assert not store.path.exists()


def test_validate_requires_eyj_header():
    token = make_jwt()
    header, rest = token.split(".", 1)
    with pytest.raises(TokenFormatError):
        validate_token("abc." + rest)


def test_valid_token_saved_and_status_ok(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    token = make_jwt(90 * 86400)
    cleaned = store.save("  " + token + "\n")
    assert cleaned == token
    assert store.read_raw() == token
    status = store.status()
    assert status.present is True
    assert status.state == "valid"
    assert status.days_left in (89, 90)
    assert status.expires_at and status.expires_at.endswith("Z")
    assert status.warning is None
    # Tokenwert darf nie in der Statusausgabe oder im repr stehen
    dumped = status.model_dump_json()
    assert token not in dumped
    assert token not in repr(store)
    assert token not in repr(status)


def test_expiring_token_warns(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt(5 * 86400 + 60))
    status = store.status()
    assert status.state == "expiring"
    assert 0 <= status.days_left <= 5
    assert status.warning and "läuft" in status.warning


def test_expired_token(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt(-3600))
    status = store.status()
    assert status.present is True
    assert status.state == "expired"
    assert status.warning is not None and "abgelaufen" in status.warning


def test_token_without_exp_is_unknown(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt(None))
    status = store.status()
    assert status.state == "unknown"
    assert status.warning is not None


def test_invalid_file_content(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("kaputt", encoding="utf-8")
    status = store.status()
    assert status.present is True
    assert status.state == "invalid"
    assert status.warning is not None


def test_status_depends_on_now(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt(100 * 86400))
    future = datetime.now(timezone.utc) + timedelta(days=95)
    status = store.status(now=future)
    assert status.state == "expiring"


def test_clear(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt())
    store.clear()
    assert store.read_raw() is None
    assert store.status().state == "missing"
    store.clear()  # zweimal löschen ist okay


@pytest.mark.skipif(os.name == "nt", reason="POSIX-Rechte auf Windows nicht prüfbar")
def test_file_permissions(tmp_path: Path):
    store = TokenStore(tmp_path / "data")
    store.save(make_jwt())
    file_mode = stat.S_IMODE(store.path.stat().st_mode)
    dir_mode = stat.S_IMODE(store.path.parent.stat().st_mode)
    assert file_mode == 0o600
    assert dir_mode == 0o700
