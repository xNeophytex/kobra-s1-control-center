"""Kamera-Sitzungsverwaltung (nur Signalisierung, ein aktiver Betrachter).

Der Server holt pro Sitzung kurzlebige Zugangsdaten über den Cloud-Dienst und
vermittelt die WebRTC-Signalisierung an den passenden Transport (Agora oder
Amazon Kinesis Video). Der Browser bleibt der WebRTC-Peer; der Videostrom läuft
direkt vom Anbieter zum Browser und nie über den Server.

Zugangsdaten (rtc_token, AWS-Keys) werden nie geloggt und nie an andere
Clients weitergegeben. Nur die Antwort-SDP und ICE-Kandidaten gehen an den
Browser.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import aiohttp

from ..bus import EventBus
from ..cloud import CloudCommandFailed, CloudUnavailable
from .ice import IceCandidate

logger = logging.getLogger("kobra.camera")

_NO_CREDENTIALS_MESSAGE = (
    "Anycubic hat keine Kamerazugangsdaten geliefert. Möglicherweise nutzt der Slicer "
    "oder die App gerade die Kamera."
)

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_START_TIMEOUT_S = 60.0
_WATCH_INTERVAL_S = 1.0
_WATCH_MISSES_BEFORE_DROP = 5
_SECRET_ATTRS = (
    "rtc_token",
    "secret_access_key",
    "session_token",
    "access_key_id",
    "encryption_key",
    "appid",
    "channel",
    "channel_name",
)


class CameraError(Exception):
    """Fehler mit HTTP-Status und deutscher Meldung für die API."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _viewer_label(session_id: str) -> str:
    return session_id[:8] + "…"


def _inactive_session() -> dict[str, Any]:
    return {
        "active": False,
        "session_id": None,
        "transport": None,
        "started_at": None,
        "viewer": None,
    }


def _sanitize_reason(text: str, credentials: Any = None) -> str:
    """Kurze Fehlerursache ohne Zugangsdaten, für Meldungen an den Browser."""
    reason = str(text or "").strip()
    if credentials is not None:
        for attr in _SECRET_ATTRS:
            try:
                value = getattr(credentials, attr, None)
            except Exception:
                value = None
            if isinstance(value, str) and len(value) >= 6:
                reason = reason.replace(value, "***")
    reason = " ".join(reason.split())
    if len(reason) > 200:
        reason = reason[:197] + "…"
    return reason


def _candidate_to_dict(candidate: Any) -> dict[str, Any]:
    if hasattr(candidate, "to_dict"):
        return candidate.to_dict()
    if isinstance(candidate, dict):
        return candidate
    return {
        "candidate": getattr(candidate, "candidate", ""),
        "sdpMid": getattr(candidate, "sdp_mid", None),
        "sdpMLineIndex": getattr(candidate, "sdp_m_line_index", None),
    }


def _transport_for(credentials: Any) -> str | None:
    """Erkennt den Kamera-Transport an den Zugangsdaten der Bibliothek."""
    name = type(credentials).__name__
    if name == "AnycubicShengwangCredentials":
        return "agora"
    if name == "AnycubicKvsCredentials":
        return "kvs"
    try:
        from anycubic_cloud_api import AnycubicKvsCredentials, AnycubicShengwangCredentials
    except Exception:
        return None
    if isinstance(credentials, AnycubicShengwangCredentials):
        return "agora"
    if isinstance(credentials, AnycubicKvsCredentials):
        return "kvs"
    return None


@dataclass
class _ActiveSession:
    session_id: str
    transport: str
    stream: Any
    started_at: str = field(default_factory=_now_iso)
    watch_task: asyncio.Task[None] | None = None


class CameraManager:
    """Verwaltet genau eine aktive Kamera-Sitzung (Signalisierung)."""

    def __init__(
        self,
        *,
        cloud: Any,
        demo_mode_enabled: Callable[[], Awaitable[bool]],
        bus: EventBus,
        logger: logging.Logger | None = None,
    ) -> None:
        self._cloud = cloud
        self._demo_mode_enabled = demo_mode_enabled
        self._bus = bus
        self._log = logger or logging.getLogger("kobra.camera")
        self._http: aiohttp.ClientSession | None = None
        self._active: _ActiveSession | None = None
        # KVS-Kandidaten, die während async_start schon eintreffen.
        self._pending_candidates: list[dict[str, Any]] | None = None
        self._lock = asyncio.Lock()
        self._closed = False
        self._background: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------ Hilfsmittel
    async def _is_demo(self) -> bool:
        try:
            return bool(await self._demo_mode_enabled())
        except Exception:
            return False

    def _camera_info(self) -> dict[str, Any]:
        try:
            info = self._cloud.camera_info()
        except Exception:
            info = None
        return info if isinstance(info, dict) else {}

    def _snapshot(self) -> Any:
        try:
            return self._cloud.snapshot()
        except Exception:
            return None

    async def _http_session(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
            )
        return self._http

    def _spawn(self, coro: Awaitable[Any]) -> None:
        """Feuert eine Hintergrundaufgabe ab und merkt sie sich."""
        try:
            task = asyncio.ensure_future(coro)
        except RuntimeError:
            return
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _safe_broadcast(self, event: dict[str, Any]) -> None:
        try:
            await self._bus.broadcast(event)
        except Exception as exc:  # Bus-Fehler dürfen die Kamera nicht stören
            self._log.debug("Kamera-Event nicht sendbar: %s", type(exc).__name__)

    def _camera_payload(self, *, demo: bool) -> dict[str, Any]:
        active = self._active
        if active is None or demo:
            session = _inactive_session()
        else:
            session = {
                "active": True,
                "session_id": active.session_id,
                "transport": active.transport,
                "started_at": active.started_at,
                "viewer": _viewer_label(active.session_id),
            }
        if demo:
            return {
                "available": None,
                "streaming": None,
                "push_state": None,
                "session": session,
            }
        info = self._camera_info()
        return {
            "available": info.get("available"),
            "streaming": info.get("streaming"),
            "push_state": info.get("push_state"),
            "session": session,
        }

    async def _broadcast_state(self, reason: str | None = None) -> None:
        payload = self._camera_payload(demo=False)
        data: dict[str, Any] = {"kind": "state", **payload}
        if reason:
            data["reason"] = reason
        await self._safe_broadcast({"type": "camera", "data": data})

    async def _broadcast_event(self, event: dict[str, Any]) -> None:
        await self._safe_broadcast(event)

    # --------------------------------------------------------------- öffentlich
    async def status(self) -> dict[str, Any]:
        demo = await self._is_demo()
        return self._camera_payload(demo=demo)

    async def start_session(self, offer_sdp: str, session_id: str) -> dict[str, Any]:
        if not isinstance(offer_sdp, str) or not offer_sdp.strip():
            raise CameraError(422, "Das SDP-Angebot fehlt.")
        if not isinstance(session_id, str) or not _SESSION_ID_RE.match(session_id):
            raise CameraError(422, "Die Sitzungskennung ist ungültig.")

        async with self._lock:
            if self._closed:
                raise CameraError(503, "Der Server wird gerade beendet.")

            if await self._is_demo():
                raise CameraError(409, "Die Kamera ist nur mit Live-Verbindung verfügbar.")

            snap = self._snapshot()
            state = getattr(snap, "state", "none")
            if state == "none":
                raise CameraError(409, "Die Kamera ist nur mit Live-Verbindung verfügbar.")

            if self._active is not None:
                raise CameraError(
                    409, "Es ist bereits eine Kamera-Sitzung aktiv. Bitte zuerst stoppen."
                )

            if state != "ok" or getattr(snap, "mqtt", "off") != "connected":
                raise CameraError(503, "Keine Verbindung zur Anycubic Cloud.")

            if self._camera_info().get("available") is False:
                raise CameraError(409, "Der Drucker meldet keine Kamera.")

            credentials = await self._open_credentials()
            if credentials is None:
                raise CameraError(502, _NO_CREDENTIALS_MESSAGE)

            transport = _transport_for(credentials)
            if transport is None:
                raise CameraError(502, "Unbekannter Kamera-Transport.")

            http = await self._http_session()
            # KVS kann Kandidaten des Druckers schon vor der Antwort-SDP liefern.
            self._pending_candidates = []
            stream: Any = self._build_stream(http, transport, credentials)
            try:
                answer_sdp = await asyncio.wait_for(
                    stream.async_start(offer_sdp=offer_sdp, session_id=session_id),
                    timeout=_START_TIMEOUT_S,
                )
            except asyncio.TimeoutError as exc:
                self._pending_candidates = None
                await self._close_stream(stream)
                raise CameraError(
                    502, "Kamera-Sitzung konnte nicht geöffnet werden: Zeitüberschreitung."
                ) from exc
            except Exception as exc:
                self._pending_candidates = None
                await self._close_stream(stream)
                reason = _sanitize_reason(exc, credentials) or type(exc).__name__
                self._log.warning(
                    "Kamera-Start fehlgeschlagen (%s): %s", transport, reason
                )
                raise CameraError(
                    502, f"Kamera-Sitzung konnte nicht geöffnet werden: {reason}"
                ) from exc

            active = _ActiveSession(
                session_id=session_id, transport=transport, stream=stream
            )
            self._active = active
            pending, self._pending_candidates = self._pending_candidates or [], None
            self._log.info("Kamera-Sitzung gestartet (%s).", transport)
            for data in pending:
                self._emit_candidate(session_id, data)

            if self._closed:
                self._active = None
                self._pending_candidates = None
                await self._close_stream(stream)
                raise CameraError(503, "Der Server wird gerade beendet.")

            active.watch_task = asyncio.create_task(
                self._watch(active), name=f"kobra-camera-watch-{session_id[:8]}"
            )

        await self._broadcast_state()
        return {
            "answer_sdp": answer_sdp,
            "session_id": session_id,
            "transport": transport,
        }

    async def add_candidate(self, session_id: str, candidate: dict[str, Any]) -> None:
        active = self._active
        if active is None or active.session_id != session_id:
            raise CameraError(409, "Keine aktive Kamera-Sitzung.")
        try:
            ice = IceCandidate.from_dict(candidate)
        except (ValueError, TypeError) as exc:
            raise CameraError(422, "Ungültiger ICE-Kandidat.") from exc
        try:
            await active.stream.async_add_candidate(ice)
        except Exception as exc:
            # Ein einzelner Kandidat darf die Sitzung nicht abbrechen.
            self._log.debug("ICE-Kandidat nicht angenommen: %s", type(exc).__name__)

    async def stop_session(self, reason: str | None = None) -> None:
        try:
            async with self._lock:
                active = self._active
                if active is None:
                    return
                self._active = None
                self._cancel_watch(active)
                await self._close_stream(active.stream)
                self._log.info("Kamera-Sitzung beendet (%s).", reason or "stop")
            await self._broadcast_state(reason=reason)
        except Exception as exc:
            self._log.debug("Kamera-Stopp: %s", type(exc).__name__)

    async def shutdown(self) -> None:
        self._closed = True
        await self.stop_session("shutdown")
        http, self._http = self._http, None
        if http is not None and not http.closed:
            with contextlib.suppress(Exception):
                await http.close()
        for task in list(self._background):
            task.cancel()
        self._background.clear()

    # ------------------------------------------------------------------ intern
    async def _open_credentials(self) -> Any:
        try:
            return await self._cloud.open_camera_credentials()
        except CloudUnavailable as exc:
            raise CameraError(503, "Keine Verbindung zur Anycubic Cloud.") from exc
        except CloudCommandFailed as exc:
            raise CameraError(502, _NO_CREDENTIALS_MESSAGE) from exc
        except Exception as exc:
            self._log.warning("Kamerazugang fehlgeschlagen: %s", type(exc).__name__)
            raise CameraError(
                502, "Kamerazugang konnte nicht geholt werden."
            ) from exc

    def _build_stream(self, http: aiohttp.ClientSession, transport: str, credentials: Any) -> Any:
        if transport == "agora":
            from .agora import AgoraStreamSession

            return AgoraStreamSession(session=http, credentials=credentials, logger=self._log)
        from .kvs import KvsStreamSession

        return KvsStreamSession(
            session=http,
            credentials=credentials,
            logger=self._log,
            on_candidate=self._on_kvs_candidate,
            push_state=self._push_state,
        )

    def _push_state(self) -> str | None:
        state = self._camera_info().get("push_state")
        return str(state) if state is not None else None

    def _on_kvs_candidate(self, candidate: Any) -> None:
        """Callback des KVS-Lesers: Kandidat des Druckers an die Browser geben."""
        data = _candidate_to_dict(candidate)
        active = self._active
        if active is None:
            # Während async_start puffern; start_session sendet danach aus.
            if self._pending_candidates is not None:
                self._pending_candidates.append(data)
            return
        self._emit_candidate(active.session_id, data)

    def _emit_candidate(self, session_id: str, data: dict[str, Any]) -> None:
        event = {
            "type": "camera",
            "data": {
                "kind": "candidate",
                "session_id": session_id,
                "candidate": data,
            },
        }
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._broadcast_event(event))

    async def _watch(self, active: _ActiveSession) -> None:
        """Räumt eine Sitzung auf, wenn ihr Signalisierungskanal wegbricht."""
        misses = 0
        try:
            while True:
                await asyncio.sleep(_WATCH_INTERVAL_S)
                if self._active is not active:
                    return
                try:
                    connected = getattr(active.stream, "is_connected", True)
                except Exception:
                    connected = False
                if connected is False:
                    misses += 1
                    if misses >= _WATCH_MISSES_BEFORE_DROP:
                        await self._expire(active)
                        return
                else:
                    misses = 0
        except asyncio.CancelledError:
            return

    async def _expire(self, active: _ActiveSession) -> None:
        async with self._lock:
            if self._active is not active:
                return
            self._active = None
            # Der Watchdog beendet sich selbst; nicht auf sich selbst warten.
            active.watch_task = None
            await self._close_stream(active.stream)
            self._log.info("Kamera-Sitzung verloren (Signalisierung getrennt).")
        await self._broadcast_state(reason="connection_lost")

    @staticmethod
    def _cancel_watch(active: _ActiveSession) -> None:
        task, active.watch_task = active.watch_task, None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    @staticmethod
    async def _close_stream(stream: Any) -> None:
        try:
            await stream.async_close()
        except Exception:
            pass
