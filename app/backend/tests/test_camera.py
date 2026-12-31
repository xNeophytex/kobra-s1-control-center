"""Tests für die Kamera-Signalisierung (Welle 3).

Kein Netzwerk, keine echten Zugangsdaten: Cloud, Transport-Sitzungen und Bus
sind Attrappen. Die Agora-Tests aus hass-anycubic liegen in
`test_camera_agora.py`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.camera import router as camera_router
from kobra.camera import manager as manager_module
from kobra.camera.ice import IceCandidate
from kobra.camera.kvs import KvsStreamSession
from kobra.camera.kvs.sigv4 import AwsCredentials, presigned_wss_url, signed_json_post
from kobra.camera.manager import CameraError, CameraManager
from kobra.cloud import CloudCommandFailed, CloudUnavailable

_ORIGINAL_BUILD_STREAM = CameraManager._build_stream

# --------------------------------------------------------------------------
# Attrappen
# --------------------------------------------------------------------------


class AnycubicShengwangCredentials:
    """Attrappe mit dem Klassennamen der Bibliothek (Agora)."""

    def __init__(self) -> None:
        self.appid = "app-secret-123456"
        self.channel = "chan-secret-123456"
        self.rtc_token = "rtc-token-secret-123456"
        self.encryption_key = "encryption-key-secret-123456"
        self.client_uid = 42


class AnycubicKvsCredentials:
    """Attrappe mit dem Klassennamen der Bibliothek (Kinesis Video)."""

    def __init__(self) -> None:
        self.region = "eu-central-1"
        self.access_key_id = "AKIASECRETKEY123456"
        self.secret_access_key = "secret-access-key-123456"
        self.session_token = "session-token-secret-123456"
        self.channel_name = "channel-secret-123456"


class FakeCloud:
    def __init__(self, *, state: str = "ok", mqtt: str = "connected") -> None:
        self.snapshot_value = SimpleNamespace(
            state=state, mqtt=mqtt, epoch=1, last_update=None, message=None
        )
        self.info: dict | None = {
            "available": True,
            "streaming": False,
            "push_state": None,
        }
        self.credentials: object | None = AnycubicShengwangCredentials()
        self.error: BaseException | None = None
        self.open_calls = 0

    def snapshot(self):
        return self.snapshot_value

    def camera_info(self):
        return self.info

    async def open_camera_credentials(self):
        self.open_calls += 1
        if self.error is not None:
            raise self.error
        return self.credentials


class FakeBus:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)

    def camera_events(self, kind: str | None = None) -> list[dict]:
        out = [
            e["data"]
            for e in self.events
            if e.get("type") == "camera"
        ]
        if kind is not None:
            out = [d for d in out if d.get("kind") == kind]
        return out


class FakeStream:
    def __init__(self, answer: str = "v=0\r\ns=answer\r\n", error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.started: list[tuple[str, str]] = []
        self.candidates: list[IceCandidate] = []
        self.closed = 0
        self.is_connected = True
        self.fail_add_candidate = False

    async def async_start(self, *, offer_sdp: str, session_id: str) -> str:
        self.started.append((offer_sdp, session_id))
        if self.error is not None:
            raise self.error
        return self.answer

    async def async_add_candidate(self, candidate: IceCandidate) -> None:
        if self.fail_add_candidate:
            raise RuntimeError("socket zu")
        self.candidates.append(candidate)

    async def async_close(self) -> None:
        self.closed += 1
        self.is_connected = False


async def _demo_false() -> bool:
    return False


async def _demo_true() -> bool:
    return True


class Harness:
    """Baut Manager + Attrappen für einen Test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, demo: bool = False) -> None:
        self.cloud = FakeCloud()
        self.bus = FakeBus()
        self.http = SimpleNamespace(closed=False)

        async def _close_http() -> None:
            self.http.closed = True

        self.http.close = _close_http
        self.streams: list[FakeStream] = []
        self.built: list[tuple[str, object]] = []

        async def fake_http_session(_self):
            return self.http

        def fake_build(_self, http, transport, credentials):
            self.built.append((transport, credentials))
            if self.streams:
                return self.streams.pop(0)
            return FakeStream()

        monkeypatch.setattr(CameraManager, "_http_session", fake_http_session)
        monkeypatch.setattr(CameraManager, "_build_stream", fake_build)
        self.manager = CameraManager(
            cloud=self.cloud,
            demo_mode_enabled=_demo_true if demo else _demo_false,
            bus=self.bus,
        )
        # Der echte Manager legt seine HTTP-Sitzung selbst an; im Test ist es
        # die Attrappe, damit shutdown() das Schließen prüfen kann.
        self.manager._http = self.http


def _run(coro) -> None:
    asyncio.run(coro)


# --------------------------------------------------------------------------
# ICE-Typ
# --------------------------------------------------------------------------


def test_ice_candidate_roundtrip() -> None:
    ice = IceCandidate.from_dict(
        {"candidate": "candidate:1 1 udp 1 10.0.0.5 5000 typ host", "sdpMid": "0", "sdpMLineIndex": 0}
    )
    assert ice.candidate.startswith("candidate:1")
    assert ice.sdp_mid == "0"
    assert ice.sdp_m_line_index == 0
    assert ice.to_dict() == {
        "candidate": "candidate:1 1 udp 1 10.0.0.5 5000 typ host",
        "sdpMid": "0",
        "sdpMLineIndex": 0,
    }


def test_ice_candidate_optional_fields_and_errors() -> None:
    ice = IceCandidate.from_dict({"candidate": " candidate:x ", "sdpMid": None, "sdpMLineIndex": True})
    assert ice.candidate == "candidate:x"
    assert ice.sdp_mid is None
    assert ice.sdp_m_line_index is None
    for bad in ({}, {"candidate": "  "}, "nope", {"candidate": 1}):
        with pytest.raises((ValueError, TypeError)):
            IceCandidate.from_dict(bad)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def test_status_demo_nulls_and_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch, demo=True)
    h.cloud.info = {"available": True, "streaming": True, "push_state": "pushStarted"}

    async def body() -> None:
        status = await h.manager.status()
        assert status == {
            "available": None,
            "streaming": None,
            "push_state": None,
            "session": {
                "active": False,
                "session_id": None,
                "transport": None,
                "started_at": None,
                "viewer": None,
            },
        }

    _run(body())


def test_status_live_uses_camera_info(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.info = {"available": True, "streaming": True, "push_state": "pushStarted"}

    async def body() -> None:
        status = await h.manager.status()
        assert status["available"] is True
        assert status["streaming"] is True
        assert status["push_state"] == "pushStarted"
        assert status["session"]["active"] is False

    _run(body())


def test_status_without_camera_info_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.info = None
    h.cloud.snapshot_value = SimpleNamespace(state="none", mqtt="off", epoch=0)

    async def body() -> None:
        status = await h.manager.status()
        assert status["available"] is None
        assert status["streaming"] is None
        assert status["push_state"] is None
        assert status["session"]["active"] is False

    _run(body())


# --------------------------------------------------------------------------
# Start-Ablehnungen
# --------------------------------------------------------------------------


def _expect_error(coro, status_code: int, contains: str) -> CameraError:
    with pytest.raises(CameraError) as info:
        asyncio.run(coro)
    assert info.value.status_code == status_code
    assert contains.lower() in info.value.message.lower()
    return info.value


def test_start_rejected_in_demo(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch, demo=True)
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 409, "nur mit Live-Verbindung")
    assert h.cloud.open_calls == 0
    assert h.bus.events == []


def test_start_rejected_without_source(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.snapshot_value = SimpleNamespace(state="none", mqtt="off", epoch=0)
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 409, "nur mit Live-Verbindung")
    assert h.cloud.open_calls == 0


def test_start_rejected_when_cloud_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.snapshot_value = SimpleNamespace(state="checking", mqtt="connecting", epoch=1)
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 503, "Keine Verbindung")

    h.cloud.snapshot_value = SimpleNamespace(state="ok", mqtt="connecting", epoch=1)
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 503, "Keine Verbindung")

    h.cloud.snapshot_value = SimpleNamespace(state="rejected", mqtt="off", epoch=1)
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 503, "Keine Verbindung")
    assert h.cloud.open_calls == 0


def test_start_rejected_when_printer_has_no_camera(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.info = {"available": False, "streaming": None, "push_state": None}
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 409, "meldet keine Kamera")
    assert h.cloud.open_calls == 0


def test_start_rejected_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.credentials = None
    _expect_error(
        h.manager.start_session("v=0", "session-abc123"), 502, "keine Kamerazugangsdaten"
    )


def test_start_rejected_on_cloud_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.error = CloudUnavailable("weg")
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 503, "Keine Verbindung")


def test_start_rejected_on_cloud_command_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.error = CloudCommandFailed("abgelehnt")
    _expect_error(
        h.manager.start_session("v=0", "session-abc123"), 502, "keine Kamerazugangsdaten"
    )


def test_start_rejected_on_unknown_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.credentials = object()
    _expect_error(h.manager.start_session("v=0", "session-abc123"), 502, "Unbekannter Kamera-Transport")


def test_start_rejects_bad_input(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    _expect_error(h.manager.start_session("   ", "session-abc123"), 422, "SDP-Angebot")
    _expect_error(h.manager.start_session("v=0", "kurz"), 422, "Sitzungskennung")
    _expect_error(h.manager.start_session("v=0", "mit leerzeichen 123"), 422, "Sitzungskennung")


def test_kvs_candidates_during_start_are_buffered(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.credentials = AnycubicKvsCredentials()
    manager = h.manager

    class EarlyCandidateStream(FakeStream):
        async def async_start(self, *, offer_sdp: str, session_id: str) -> str:
            manager._on_kvs_candidate(
                SimpleNamespace(
                    candidate="candidate:early 1 udp 1 10.0.0.9 5000 typ host",
                    sdp_mid="0",
                    sdp_m_line_index=0,
                )
            )
            return await super().async_start(offer_sdp=offer_sdp, session_id=session_id)

    h.streams.append(EarlyCandidateStream())

    async def body() -> None:
        result = await manager.start_session("v=0", "session-early123")
        assert result["transport"] == "kvs"
        for _ in range(3):
            await asyncio.sleep(0)
        candidates = h.bus.camera_events("candidate")
        assert len(candidates) == 1
        assert candidates[0]["session_id"] == "session-early123"
        assert candidates[0]["candidate"] == {
            "candidate": "candidate:early 1 udp 1 10.0.0.9 5000 typ host",
            "sdpMid": "0",
            "sdpMLineIndex": 0,
        }
        await manager.stop_session("user")

    _run(body())


# --------------------------------------------------------------------------
# Erfolgreicher Start, ein Betrachter, Kandidaten
# --------------------------------------------------------------------------


def test_start_success_agora_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    stream = FakeStream(answer="v=0\r\ns=agora-answer\r\n")
    h.streams.append(stream)

    async def body() -> None:
        result = await h.manager.start_session("v=0\r\ns=offer\r\n", "session-abc123")
        assert result == {
            "answer_sdp": "v=0\r\ns=agora-answer\r\n",
            "session_id": "session-abc123",
            "transport": "agora",
        }
        assert stream.started == [("v=0\r\ns=offer\r\n", "session-abc123")]
        assert h.built and h.built[0][0] == "agora"
        assert isinstance(h.built[0][1], AnycubicShengwangCredentials)

        states = h.bus.camera_events("state")
        assert states, "Start muss ein Kamera-Statusereignis senden"
        last = states[-1]
        assert last["session"]["active"] is True
        assert last["session"]["session_id"] == "session-abc123"
        assert last["session"]["transport"] == "agora"
        assert last["session"]["viewer"] == "session-…"
        assert last["session"]["started_at"]

        status = await h.manager.status()
        assert status["session"]["active"] is True
        assert status["session"]["transport"] == "agora"

    _run(body())


def test_second_viewer_rejected_while_active(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.streams.append(FakeStream())

    async def body() -> None:
        await h.manager.start_session("v=0", "session-first-1")
        with pytest.raises(CameraError) as info:
            await h.manager.start_session("v=0", "session-second-2")
        assert info.value.status_code == 409
        assert "bereits eine Kamera-Sitzung aktiv" in info.value.message
        assert h.cloud.open_calls == 1

    _run(body())


def test_start_failure_sanitizes_credentials_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="kobra")
    h = Harness(monkeypatch)
    creds = AnycubicShengwangCredentials()
    h.cloud.credentials = creds
    stream = FakeStream(error=RuntimeError(f"gateway rejected {creds.rtc_token} / {creds.channel}"))
    h.streams.append(stream)

    async def body() -> None:
        with pytest.raises(CameraError) as info:
            await h.manager.start_session("v=0", "session-abc123")
        assert info.value.status_code == 502
        message = info.value.message
        assert "Kamera-Sitzung konnte nicht geöffnet werden" in message
        for secret in (creds.rtc_token, creds.channel, creds.appid, creds.encryption_key):
            assert secret not in message
            assert secret not in caplog.text
        assert stream.closed == 1
        status = await h.manager.status()
        assert status["session"]["active"] is False
        assert all(not d["session"]["active"] for d in h.bus.camera_events("state"))

    _run(body())


def test_start_timeout_is_mapped(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    monkeypatch.setattr(manager_module, "_START_TIMEOUT_S", 0.05)

    class SlowStream(FakeStream):
        async def async_start(self, *, offer_sdp: str, session_id: str) -> str:
            await asyncio.sleep(1.0)
            return self.answer

    slow = SlowStream()
    h.streams.append(slow)

    async def body() -> None:
        with pytest.raises(CameraError) as info:
            await h.manager.start_session("v=0", "session-abc123")
        assert info.value.status_code == 502
        assert "Zeitüberschreitung" in info.value.message
        assert slow.closed == 1

    _run(body())


def test_candidates_forwarded_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    stream = FakeStream()
    h.streams.append(stream)

    async def body() -> None:
        await h.manager.start_session("v=0", "session-abc123")
        await h.manager.add_candidate(
            "session-abc123",
            {"candidate": "candidate:1 1 udp 1 10.0.0.5 5000 typ host", "sdpMid": "0", "sdpMLineIndex": 0},
        )
        assert len(stream.candidates) == 1
        assert isinstance(stream.candidates[0], IceCandidate)
        assert stream.candidates[0].sdp_m_line_index == 0

        with pytest.raises(CameraError) as info:
            await h.manager.add_candidate("session-andere-9", {"candidate": "candidate:2"})
        assert info.value.status_code == 409

        with pytest.raises(CameraError) as info:
            await h.manager.add_candidate("session-abc123", {"candidate": ""})
        assert info.value.status_code == 422

        # Ein Fehler im Transport darf die Anfrage nicht abbrechen.
        stream.fail_add_candidate = True
        await h.manager.add_candidate("session-abc123", {"candidate": "candidate:3"})

    _run(body())


def test_candidate_without_session_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    _expect_error(
        h.manager.add_candidate("session-abc123", {"candidate": "candidate:1"}), 409, "Keine aktive"
    )


# --------------------------------------------------------------------------
# Kinesis Video: Transport, Kandidat vom Drucker, Kandidat zum Drucker
# --------------------------------------------------------------------------


def test_kvs_start_uses_kvs_stream_and_emits_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.cloud.credentials = AnycubicKvsCredentials()
    h.cloud.info = {"available": True, "streaming": None, "push_state": "pushStarted"}
    created: list[dict] = []

    class FakeKvsStream(FakeStream):
        def __init__(self, **kwargs) -> None:
            super().__init__(answer="v=0\r\ns=kvs-answer\r\n")
            created.append(kwargs)

    monkeypatch.setattr("kobra.camera.kvs.KvsStreamSession", FakeKvsStream)

    # Für diesen Test den echten _build_stream-Pfad nutzen, der die gepatchte
    # KvsStreamSession-Klasse instanziiert.
    monkeypatch.setattr(CameraManager, "_build_stream", _ORIGINAL_BUILD_STREAM)

    async def body() -> None:
        result = await h.manager.start_session("v=0", "kvs-session-1")
        assert result["transport"] == "kvs"
        assert result["answer_sdp"].endswith("kvs-answer\r\n") or "kvs-answer" in result["answer_sdp"]
        assert created and callable(created[0]["on_candidate"])
        assert created[0]["push_state"]() == "pushStarted"

        created[0]["on_candidate"](IceCandidate("candidate:printer 1 udp 1 10.0.0.9 6000 typ host", "0", 0))
        await asyncio.sleep(0.02)
        candidates = h.bus.camera_events("candidate")
        assert len(candidates) == 1
        assert candidates[0]["session_id"] == "kvs-session-1"
        assert candidates[0]["candidate"] == {
            "candidate": "candidate:printer 1 udp 1 10.0.0.9 6000 typ host",
            "sdpMid": "0",
            "sdpMLineIndex": 0,
        }
        blob = json.dumps(h.bus.events)
        for secret in (
            h.cloud.credentials.secret_access_key,
            h.cloud.credentials.session_token,
            h.cloud.credentials.access_key_id,
        ):
            assert secret not in blob

    _run(body())


def test_kvs_session_answer_and_candidate_handling() -> None:
    """Der übernommene KVS-Leser nutzt unseren IceCandidate-Typ."""
    creds = AnycubicKvsCredentials()
    received: list[IceCandidate] = []
    session = KvsStreamSession(
        session=MagicMock(),
        credentials=creds,
        logger=logging.getLogger("test.camera.kvs"),
        on_candidate=received.append,
        push_state=lambda: None,
    )

    async def body() -> None:
        session._answer = asyncio.get_running_loop().create_future()
        answer_payload = base64.b64encode(json.dumps({"sdp": "v=0\r\ns=printer\r\n"}).encode()).decode()
        session._handle(json.dumps({"messageType": "SDP_ANSWER", "messagePayload": answer_payload}))
        assert await session._answer == "v=0\r\ns=printer\r\n"

        candidate_payload = base64.b64encode(
            json.dumps(
                {
                    "candidate": "candidate:7 1 udp 1 10.0.0.7 7000 typ srflx",
                    "sdpMid": "0",
                    "sdpMLineIndex": 0,
                }
            ).encode()
        ).decode()
        session._handle(json.dumps({"messageType": "ICE_CANDIDATE", "messagePayload": candidate_payload}))
        assert len(received) == 1
        assert isinstance(received[0], IceCandidate)
        assert received[0].candidate.startswith("candidate:7")
        assert received[0].sdp_mid == "0"
        assert received[0].sdp_m_line_index == 0

        # Kandidat vom Browser an Kinesis: Feldnamen wie in der SDK.
        sent: list[tuple[str, dict]] = []

        async def fake_send(action: str, payload: dict) -> None:
            sent.append((action, payload))

        session._async_send = fake_send  # type: ignore[method-assign]
        await session._async_send_candidate(IceCandidate("candidate:browser 1 udp 1 10.0.0.2 8000 typ host", "0", 0))
        assert sent == [
            (
                "ICE_CANDIDATE",
                {
                    "candidate": "candidate:browser 1 udp 1 10.0.0.2 8000 typ host",
                    "sdpMid": "0",
                    "sdpMLineIndex": 0,
                },
            )
        ]

    _run(body())


def test_kvs_sigv4_signing() -> None:
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)
    creds = AwsCredentials("AKIDEXAMPLE", "secret-key-value", "session-token-value")
    body, headers = signed_json_post(
        "https://kinesisvideo.eu-central-1.amazonaws.com/describeSignalingChannel",
        {"ChannelName": "printer-channel"},
        creds,
        "eu-central-1",
        now=now,
    )
    assert json.loads(body) == {"ChannelName": "printer-channel"}
    assert headers["x-amz-date"] == "20261229T120000Z"
    assert headers["x-amz-security-token"] == "session-token-value"
    assert "host" not in headers
    assert headers["authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261229/eu-central-1/kinesisvideo/aws4_request"
    )
    assert "SignedHeaders=content-type;host;x-amz-date;x-amz-security-token" in headers["authorization"]
    assert re.search(r"Signature=[0-9a-f]{64}$", headers["authorization"])

    url = presigned_wss_url(
        "wss://abc.kinesisvideo.eu-central-1.amazonaws.com/",
        {"X-Amz-ChannelARN": "arn:aws:kinesisvideo:eu-central-1:1:channel/abc/1", "X-Amz-ClientId": "kobra-1"},
        creds,
        "eu-central-1",
        now=now,
    )
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert parts.scheme == "wss"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == ["299"]
    assert query["X-Amz-Security-Token"] == ["session-token-value"]
    assert query["X-Amz-ClientId"] == ["kobra-1"]
    assert re.fullmatch(r"[0-9a-f]{64}", query["X-Amz-Signature"][0])


def test_vendored_camera_modules_have_no_homeassistant_imports() -> None:
    root = Path(__file__).resolve().parents[1] / "kobra" / "camera"
    forbidden = re.compile(r"^\s*(from|import)\s+(homeassistant|webrtc_models)\b", re.M)
    files = list((root / "agora").glob("*.py")) + list((root / "kvs").glob("*.py"))
    assert len(files) >= 10
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not forbidden.search(text), f"verbotener Import in {path.name}"
        assert "Übernommen aus hass-anycubic (GPL-3.0-or-later)" in text, f"Herkunftshinweis fehlt in {path.name}"


# --------------------------------------------------------------------------
# Stopp, Watchdog, Herunterfahren
# --------------------------------------------------------------------------


def test_stop_session_closes_and_emits_state(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    stream = FakeStream()
    h.streams.append(stream)

    async def body() -> None:
        await h.manager.start_session("v=0", "session-abc123")
        await h.manager.stop_session("user")
        assert stream.closed == 1
        status = await h.manager.status()
        assert status["session"]["active"] is False
        states = h.bus.camera_events("state")
        assert states[-1]["session"]["active"] is False
        assert states[-1]["reason"] == "user"

        # Zweiter Stopp ist harmlos und sendet nichts Neues.
        count = len(h.bus.events)
        await h.manager.stop_session("user")
        assert len(h.bus.events) == count
        assert stream.closed == 1

    _run(body())


def test_stop_after_failed_start_is_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)

    async def body() -> None:
        await h.manager.stop_session("quelle")
        assert h.bus.events == []

    _run(body())


def test_watchdog_expires_lost_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager_module, "_WATCH_INTERVAL_S", 0.01)
    monkeypatch.setattr(manager_module, "_WATCH_MISSES_BEFORE_DROP", 2)
    h = Harness(monkeypatch)
    stream = FakeStream()
    h.streams.append(stream)

    async def body() -> None:
        await h.manager.start_session("v=0", "session-abc123")
        stream.is_connected = False
        await asyncio.sleep(0.2)
        status = await h.manager.status()
        assert status["session"]["active"] is False
        assert stream.closed == 1
        states = h.bus.camera_events("state")
        assert states[-1]["session"]["active"] is False
        assert states[-1]["reason"] == "connection_lost"

    _run(body())


def test_shutdown_closes_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    stream = FakeStream()
    h.streams.append(stream)

    async def body() -> None:
        await h.manager.start_session("v=0", "session-abc123")
        await h.manager.shutdown()
        assert stream.closed == 1
        assert h.http.closed is True
        status = await h.manager.status()
        assert status["session"]["active"] is False
        with pytest.raises(CameraError) as info:
            await h.manager.start_session("v=0", "session-abc456")
        assert info.value.status_code == 503

    _run(body())


def test_stream_close_errors_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)

    class BadCloseStream(FakeStream):
        async def async_close(self) -> None:
            raise RuntimeError("schon zu")

    h.streams.append(BadCloseStream())

    async def body() -> None:
        await h.manager.start_session("v=0", "session-abc123")
        await h.manager.stop_session("user")
        assert (await h.manager.status())["session"]["active"] is False

    _run(body())


# --------------------------------------------------------------------------
# HTTP-Router
# --------------------------------------------------------------------------


def _router_client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Harness]:
    h = Harness(monkeypatch)
    app = FastAPI()
    app.include_router(camera_router)
    app.state.camera = h.manager
    return TestClient(app), h


def test_router_status_and_missing_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    client, h = _router_client(monkeypatch)
    h.cloud.info = {"available": True, "streaming": False, "push_state": None}
    r = client.get("/api/camera/status")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["session"]["active"] is False

    app2 = FastAPI()
    app2.include_router(camera_router)
    r2 = TestClient(app2).get("/api/camera/status")
    assert r2.status_code == 503
    assert "nicht eingerichtet" in r2.json()["detail"]


def test_router_full_session_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    client, h = _router_client(monkeypatch)
    stream = FakeStream(answer="v=0\r\ns=answer\r\n")
    h.streams.append(stream)

    r = client.post(
        "/api/camera/session",
        json={"offer_sdp": "v=0\r\ns=offer\r\n", "session_id": "session-abc123"},
    )
    assert r.status_code == 200
    assert r.json() == {
        "answer_sdp": "v=0\r\ns=answer\r\n",
        "session_id": "session-abc123",
        "transport": "agora",
    }

    r = client.post(
        "/api/camera/candidates",
        json={
            "session_id": "session-abc123",
            "candidate": {"candidate": "candidate:1 1 udp 1 10.0.0.5 5000 typ host", "sdpMid": "0", "sdpMLineIndex": 0},
        },
    )
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert len(stream.candidates) == 1
    assert stream.candidates[0].candidate.startswith("candidate:1")

    # Ein zweiter Betrachter bekommt die deutsche 409-Meldung.
    r = client.post(
        "/api/camera/session",
        json={"offer_sdp": "v=0", "session_id": "session-second-2"},
    )
    assert r.status_code == 409
    assert "bereits eine Kamera-Sitzung aktiv" in r.json()["detail"]

    # Falsche Sitzungskennung für Kandidaten.
    r = client.post(
        "/api/camera/candidates",
        json={"session_id": "session-falsch-9", "candidate": {"candidate": "candidate:2"}},
    )
    assert r.status_code == 409

    r = client.delete("/api/camera/session")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert stream.closed == 1
    assert client.get("/api/camera/status").json()["session"]["active"] is False


def test_router_validation_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _router_client(monkeypatch)
    r = client.post("/api/camera/session", json={"offer_sdp": "", "session_id": "x"})
    assert r.status_code == 422
    r = client.post("/api/camera/session", json={"offer_sdp": "v=0", "session_id": "mit leerzeichen!"})
    assert r.status_code == 422
    r = client.post("/api/camera/candidates", json={"session_id": "s", "candidate": {"candidate": ""}})
    assert r.status_code == 422
    r = client.post(
        "/api/camera/candidates",
        json={"session_id": "session-abc123", "candidate": {"candidate": "c", "sdpMLineIndex": -1}},
    )
    assert r.status_code == 422
