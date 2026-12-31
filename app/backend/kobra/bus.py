"""In-Memory-Event-Bus und WebSocket-Verteiler."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket


class EventBus:
    def __init__(self) -> None:
        self._connections: dict[WebSocket, asyncio.Lock] = {}
        self._sessions: dict[WebSocket, str | None] = {}

    @property
    def count(self) -> int:
        return len(self._connections)

    def add(self, ws: WebSocket, session: str | None = None) -> None:
        self._connections[ws] = asyncio.Lock()
        self._sessions[ws] = session

    def remove(self, ws: WebSocket) -> None:
        self._connections.pop(ws, None)
        self._sessions.pop(ws, None)

    async def send(self, ws: WebSocket, event: dict[str, Any]) -> bool:
        lock = self._connections.get(ws)
        if lock is None:
            return False
        try:
            async with lock:
                await ws.send_json(event)
            return True
        except Exception:
            self.remove(ws)
            return False

    async def broadcast(self, event: dict[str, Any]) -> None:
        for ws in list(self._connections.keys()):
            await self.send(ws, event)

    async def _close(self, ws: WebSocket, code: int, reason: str) -> None:
        self.remove(ws)
        try:
            await ws.close(code=code, reason=reason)
        except Exception:
            pass

    async def close_session(
        self,
        session: str | None,
        code: int = 4401,
        reason: str = "Sitzung beendet",
    ) -> None:
        """Nur WebSockets mit genau dieser Sitzung schließen (Einzel-Abmeldung)."""
        for ws in list(self._connections.keys()):
            if self._sessions.get(ws) == session:
                await self._close(ws, code, reason)

    async def close_all(self, code: int = 4401, reason: str = "Sitzung beendet") -> None:
        """Alle offenen WebSockets schließen (z. B. nach Abmelden aller Geräte)."""
        for ws in list(self._connections.keys()):
            await self._close(ws, code, reason)
