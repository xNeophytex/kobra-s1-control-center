"""WebSocket-Endpunkt /ws: hello, state, setup, ping/pong."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..auth import COOKIE_NAME, origin_matches_host
from ..controller import utc_now_iso

router = APIRouter()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    controller = ws.app.state.controller
    bus = controller.bus

    # WebSockets sind nicht durch die Same-Origin-Regel des Browsers geschützt.
    # Deshalb Herkunft und (falls aktiv) Sitzung vor dem Eintragen prüfen.
    rejection: int | None = None
    session_cookie = ws.cookies.get(COOKIE_NAME)
    expiry_task: asyncio.Task | None = None
    auth = getattr(ws.app.state, "auth", None)
    remaining: float | None = None
    if not origin_matches_host(ws.headers.get("origin"), ws.headers.get("host")):
        rejection = 4403
    else:
        if auth is not None and not auth.authenticated(session_cookie):
            rejection = 4401
        elif auth is not None and auth.enabled and not auth.corrupt:
            remaining = auth.session_remaining(session_cookie)
    if rejection is not None:
        await ws.accept()
        await ws.close(code=rejection)
        return

    await ws.accept()
    bus.add(ws, session_cookie)
    if remaining is not None:
        expiry_task = asyncio.create_task(_expire_socket(ws, bus, remaining))
    try:
        await bus.send(ws, {"type": "hello", "data": await controller.hello()})
        state = await controller.get_state()
        await bus.send(
            ws,
            {
                "type": "state",
                "data": {
                    "printer": state.model_dump(mode="json"),
                    "timestamp": utc_now_iso(),
                },
            },
        )
        while True:
            try:
                message = await ws.receive_json()
            except WebSocketDisconnect:
                break
            except ValueError:
                # Nicht-JSON ignorieren, Verbindung bleibt offen.
                continue
            if isinstance(message, dict) and message.get("type") == "ping":
                await bus.send(ws, {"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        if expiry_task is not None:
            expiry_task.cancel()
        bus.remove(ws)


async def _expire_socket(ws: WebSocket, bus, delay: float) -> None:
    """Offene Verbindung trennen, sobald die Sitzung abgelaufen ist."""
    try:
        await asyncio.sleep(delay)
        await bus._close(ws, 4401, "Sitzung abgelaufen")
    except asyncio.CancelledError:
        pass
    except Exception:
        bus.remove(ws)
